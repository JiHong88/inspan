"""Lite mode: `init --preset lite`, `.gitignore` entries, `implementation.findings`, the one-shot `change` command,
`apply|change --observe` and `impact-review record` flags.

The structural steps stay: `change` runs validate-proposal, compile and prepare like the separate commands and leaves
their files under design/, apply still re-derives the approval requirement, and a request that needs approval stops
with exit 4 and the approve/apply commands. Approvals here are synthetic test-only records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import unittest
from unittest.mock import patch
from fs_support import symlink_or_skip

from test_artifact_model import ArtifactCase, binding, create_op
from test_drift import DriftCase
from test_impact_review import ReviewProjectCase, assessment
from test_init_preset import EXPLICIT_RISKS, PresetJourney
from inspan.core import artifact_observation as observation_api
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core import project as project_api
from inspan.core.apply_engine import prepare_apply, request_hash
from inspan.core.artifact_observation import (ArtifactObservationError, get_artifact_status, observe_change_set,
                                         record_artifact_observation)
from inspan.core.content_validation import new_project_bindings
from inspan.core.query import ModelQuery
from inspan.core.impact_review import get_impact_reviews, prepare_impact_review
from inspan.code.implementation_check import implementation_check
from inspan.core.model_store import StoreBusyError, StoreError, decode_json, encode_json, read_snapshot
from inspan.core.project import GITIGNORE_ENTRIES, GITIGNORE_HEADER, INIT_PRESETS, init_project, managed_next
from inspan.core.validate import validate_documents, validate_project

LITE = {'defaultMode': 'balanced', 'layerModes': {
    'L0': 'strict', 'L1': 'balanced', 'L2': 'balanced', 'L3': 'balanced', 'L4': 'balanced', 'L5': 'balanced',
    'L6': 'balanced'}}
WRITTEN = (GITIGNORE_HEADER + '\n' + '\n'.join(GITIGNORE_ENTRIES) + '\n').encode()
SYNTHETIC_APPROVER = 'test-only-synthetic-human'


def run(*args):
    """cli.main in this process: (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


def model_bytes(store):
    """The canonical model and history (derived caches excluded)."""
    return {path: raw for path, raw in read_snapshot(store).items() if not path.startswith('cache/')}


class LitePresetTests(PresetJourney):
    def test_lite_writes_the_exact_config_and_the_gitignore_entries(self):
        result = json.loads(self.execute('init', '--preset', 'lite', '--name', 'Lite app').stdout)
        expected = {'schemaVersion': '0.0.1', 'revision': 1, 'project': {'name': 'Lite app'},
                    'approval': {**LITE, 'requiresExplicitApprovalFor': EXPLICIT_RISKS}, 'ai': {'adapter': 'auto'},
                    'validation': {'contentSchemas': new_project_bindings()},
                    'implementation': {'findings': 'warn', 'managed': {'roots': ['.']}}}
        self.assertEqual(result['config'], expected)
        self.assertEqual(result['preset'], 'lite')
        self.assertEqual(result['next'], managed_next(self.directory))
        self.assertEqual(decode_json((self.store / 'config.json').read_bytes()), expected)
        self.assertEqual(result['gitignore'], {'path': str(self.directory / '.gitignore'), 'status': 'created',
                                               'entries': list(GITIGNORE_ENTRIES), 'added': list(GITIGNORE_ENTRIES)})
        self.assertEqual((self.directory / '.gitignore').read_bytes(), WRITTEN)
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))
        self.assertEqual(json.loads(self.execute('config').stdout), expected)
        effective = json.loads(self.execute('config', '--effective').stdout)['effective']['implementation']
        self.assertEqual(effective['findings'], 'warn')
        self.assertEqual(effective['managed'], {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved']})
        self.assertEqual(INIT_PRESETS['lite']['layerModes'], LITE['layerModes'])

    def test_lite_and_mode_are_exclusive(self):
        result = self.execute('init', '--preset', 'lite', '--mode', 'strict', code=64)
        self.assertIn('not allowed with argument', result.stderr)
        self.assertEqual(list(self.directory.iterdir()), [self.source])
        with self.assertRaises(ValueError):
            init_project(self.directory, preset='lite', mode='balanced')
        self.assertEqual(list(self.directory.iterdir()), [self.source])

    def test_lite_applies_draft_work_and_keeps_the_foundation_and_confirmed_links_reviewed(self):
        self.execute('init', '--preset', 'lite')
        _, request, _ = self.prepare(self.node('screen', 'L3', 'screen', 'Task list'))
        self.assertFalse(request['approvalRequirement']['required'], 'a new draft outside L0 applies without review')
        self.assertEqual(request['approvalRequirement']['effectiveMode'], 'balanced')
        ids = self.created(self.node('term', 'L1', 'glossary', 'Task'),
                           self.node('store', 'L4', 'data_model', 'Task storage'))
        for target in ('tmp:term', 'tmp:store'):  # balanced on L1-L6 alike: a confirmed link is reviewed
            _, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                                         self.link('tmp:feature', ids[target]))
            self.assertTrue(request['approvalRequirement']['required'], target)
            self.assertEqual(request['approvalRequirement']['balancedReviewReasons'], ['confirmed_relationship'])
        _, request, _ = self.prepare(self.node('report', 'L6', 'feature_specification', 'Report tasks'),
                                     self.link('tmp:report', ids['tmp:term'], basis='inferred'))
        self.assertFalse(request['approvalRequirement']['required'], 'a suggested link is draft work')
        _, request, _ = self.prepare(self.node('principle', 'L0', 'principle', 'Keep it simple'))
        self.assertEqual((request['approvalRequirement']['required'], request['approvalRequirement']['effectiveMode']),
                         (True, 'strict'))


class GitignoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='inspan-lite-')
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name).resolve() / 'app'
        self.app.mkdir()
        self.ignore = self.app / '.gitignore'

    def init(self, **options):
        return init_project(self.app, **options)['gitignore']

    def test_lite_creates_a_missing_gitignore(self):
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('created', list(GITIGNORE_ENTRIES)))
        self.assertEqual(self.ignore.read_bytes(), WRITTEN)

    def test_lite_appends_only_missing_entries_and_keeps_the_line_break_style(self):
        self.ignore.write_bytes(b'node_modules/\r\n.inspan.lock  ')  # CRLF, trailing blanks, no final line break
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('updated', list(GITIGNORE_ENTRIES[1:])))
        self.assertEqual(self.ignore.read_bytes(), b'node_modules/\r\n.inspan.lock  \r\n' + b'\r\n'.join(
            line.encode() for line in (GITIGNORE_HEADER, *GITIGNORE_ENTRIES[1:])) + b'\r\n')

    def test_running_again_never_duplicates_a_line(self):
        self.ignore.write_bytes(b'dist/\n')
        self.assertEqual(self.init(preset='lite')['status'], 'updated')
        written = self.ignore.read_bytes()
        shutil.rmtree(self.app / '.inspan')
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('unchanged', []))
        self.assertEqual(self.ignore.read_bytes(), written)
        lines = written.decode().splitlines()
        self.assertEqual(len(lines), len(set(lines)))
        self.assertEqual(lines, ['dist/', GITIGNORE_HEADER, *GITIGNORE_ENTRIES])

    def test_a_present_header_is_not_repeated(self):
        self.ignore.write_text(f'{GITIGNORE_HEADER}\n.inspan.lock\n', encoding='utf-8')
        self.assertEqual(self.init(preset='lite')['added'], list(GITIGNORE_ENTRIES[1:]))
        self.assertEqual(self.ignore.read_text(encoding='utf-8').splitlines(), [GITIGNORE_HEADER, *GITIGNORE_ENTRIES])

    def test_a_link_or_folder_named_gitignore_is_left_alone(self):
        outside = self.app.parent / 'shared-ignore'
        outside.write_bytes(b'shared\n')
        symlink_or_skip(self, self.ignore, outside)
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('skipped', []))
        self.assertIn('not a regular file', found['message'])
        self.assertEqual(outside.read_bytes(), b'shared\n')
        self.assertTrue((self.app / '.inspan/config.json').is_file(), 'the store is initialized all the same')
        self.ignore.unlink()
        shutil.rmtree(self.app / '.inspan')
        self.ignore.mkdir()
        self.assertEqual(self.init(preset='lite')['status'], 'skipped')
        self.assertEqual(list(self.ignore.iterdir()), [])

    def test_a_write_failure_is_reported_and_init_still_succeeds(self):
        opened = Path.open

        def refuse(path, mode='r', *args, **kwargs):
            if path.name == '.gitignore' and mode in ('ab', 'xb'):
                raise PermissionError('denied for the test')
            return opened(path, mode, *args, **kwargs)

        with patch.object(Path, 'open', refuse):
            result = init_project(self.app, preset='lite')
        self.assertEqual(result['status'], 'initialized')
        self.assertEqual((result['gitignore']['status'], result['gitignore']['added']), ('failed', []))
        self.assertIn('denied for the test', result['gitignore']['message'])
        self.assertFalse(self.ignore.exists())

    def test_other_inits_report_the_missing_entries_without_writing(self):
        found = self.init()
        self.assertEqual((found['status'], found['missing']), ('hint', list(GITIGNORE_ENTRIES)))
        self.assertIn('inspan init --preset lite', found['message'])
        self.assertFalse(self.ignore.exists())
        shutil.rmtree(self.app / '.inspan')
        self.ignore.write_bytes(b'.inspan.lock\n.inspan-*.tmp\n')
        found = self.init(mode='autonomous')
        self.assertEqual((found['status'], found['missing']), ('hint', ['.inspan/cache/', '.inspan-init-*/']))
        self.assertEqual(self.ignore.read_bytes(), b'.inspan.lock\n.inspan-*.tmp\n')
        shutil.rmtree(self.app / '.inspan')
        found = self.init(preset='greenfield')  # the other managed preset appends them as lite does
        self.assertEqual((found['status'], found['added']), ('updated', ['.inspan/cache/', '.inspan-init-*/']))
        self.assertEqual(self.ignore.read_bytes().decode().splitlines(),
                         ['.inspan.lock', '.inspan-*.tmp', GITIGNORE_HEADER, '.inspan/cache/', '.inspan-init-*/'])
        shutil.rmtree(self.app / '.inspan')
        self.ignore.write_bytes(WRITTEN)
        found = self.init(mode='strict')
        self.assertEqual((found['status'], found['missing']), ('present', []))
        self.assertNotIn('message', found)

    def test_a_leading_byte_order_mark_does_not_hide_an_entry(self):
        # Git skips a UTF-8 BOM before the first line, so that line already ignores .inspan.lock.
        self.ignore.write_bytes(b'\xef\xbb\xbf.inspan.lock\nnode_modules')
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('updated', list(GITIGNORE_ENTRIES[1:])))
        lines = self.ignore.read_bytes().split(b'\n')
        self.assertEqual(lines.count(b'.inspan.lock'), 0)
        self.assertEqual(lines[0], b'\xef\xbb\xbf.inspan.lock', 'the file is appended to, never rewritten')
        shutil.rmtree(self.app / '.inspan')
        self.assertEqual(self.init()['missing'], [], 'the hint reads the file the same way')

    def test_a_negated_entry_is_the_users_choice_and_is_not_added(self):
        self.ignore.write_bytes(b'!.inspan.lock\n')
        found = self.init(preset='lite')
        self.assertEqual((found['status'], found['added']), ('updated', list(GITIGNORE_ENTRIES[1:])))
        self.assertEqual(found['message'], 'kept the negation !.inspan.lock in .gitignore: init does not add .inspan.lock')
        self.assertNotIn(b'\n.inspan.lock\n', self.ignore.read_bytes())
        written = self.ignore.read_bytes()
        shutil.rmtree(self.app / '.inspan')
        again = self.init(preset='lite')
        self.assertEqual((again['status'], again['added'], again['message']), ('unchanged', [], found['message']))
        self.assertEqual(self.ignore.read_bytes(), written)
        shutil.rmtree(self.app / '.inspan')
        hint = self.init()
        self.assertEqual((hint['status'], hint['missing']), ('present', []))
        self.assertEqual(hint['message'], found['message'])

    def test_a_refused_init_writes_no_gitignore(self):
        (self.app / '.inspan').mkdir()
        (self.app / '.inspan' / 'notes.txt').write_bytes(b'kept\n')  # an empty .inspan is initialized
        with self.assertRaises(StoreError):
            init_project(self.app, preset='lite')
        self.assertFalse(self.ignore.exists())


class FindingsTests(DriftCase):
    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def add(): ...\n')
        self.code, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='code')

    def changed(self):
        node = ModelQuery(self.project).get_node('n_feat_012')
        op = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
              'nodeId': 'n_feat_012', 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': node['title'] + ' (lite)'}]}
        change, _, _ = self.commit_ops([op], 'findings')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('src/helper.py', b'def helper(): ...\n')
        return change['id']

    def check(self, chg):
        return implementation_check(self.project, chg, changed_files=['src/feature.py', 'src/helper.py'])

    def test_warn_reports_every_finding_as_a_warning_and_the_check_complete(self):
        chg = self.changed()
        strict = self.check(chg)
        self.assertEqual((strict['status'], strict['scope']['findings']), ('incomplete', 'error'))
        errors = {item['kind'] for item in strict['items'] if item['severity'] == 'error'}
        self.assertTrue({'stale_observation', 'unregistered_change', 'spec_without_test_code'} <= errors, errors)
        code, _, _ = run('--project', self.project, 'implementation-check', chg, '--changed-file', 'src/feature.py',
                         '--changed-file', 'src/helper.py')
        self.assertEqual(code, 1)
        config = self.read('config.json')
        config['implementation'] = {'findings': 'warn'}
        self.write('config.json', config)
        warned = self.check(chg)
        self.assertEqual((warned['status'], warned['scope']['findings']), ('complete', 'warn'))
        self.assertEqual([item['kind'] for item in warned['items']], [item['kind'] for item in strict['items']])
        for before, after in zip(strict['items'], warned['items']):
            self.assertEqual(after['severity'], 'warning')
            self.assertEqual(after.get('ruleSeverity'), 'error' if before['severity'] == 'error' else None)
        self.assertEqual(warned['summary']['errors'], 0)
        self.assertEqual(warned['summary']['warnings'], len(warned['items']))
        self.assertEqual(warned['next'], strict['next'], 'the observation commands are still offered')
        code, out, _ = run('--project', self.project, 'implementation-check', chg, '--changed-file', 'src/feature.py',
                           '--changed-file', 'src/helper.py')
        self.assertEqual((code, json.loads(out)['status']), (0, 'complete'))

    def test_the_switch_takes_error_or_warn_and_is_set_through_update_config(self):
        config = self.read('config.json')
        for value in ('off', 'warning', True):
            config['implementation'] = {'findings': value}
            errors, _ = validate_documents({'config.json': encode_json(config)})
            self.assertTrue(errors and 'findings' in errors[0], (value, errors))
        revision = self.read('config.json')['revision']
        self.commit_ops([{'opId': 'op_findings', 'action': 'update_config', 'basis': 'user_explicit',
                          'reason': 'Lite handoff', 'expectedRevision': revision,
                          'changes': [{'op': 'add', 'path': '/implementation', 'value': {'findings': 'warn'}}]}],
                        'switch')
        self.assertEqual(self.read('config.json')['implementation'], {'findings': 'warn'})
        self.assertEqual(self.check(self.changed())['status'], 'complete')


class ChangeCommandTests(PresetJourney):
    def setUp(self):
        super().setUp()
        self.execute('init', '--preset', 'lite')
        self.design = self.directory / 'design'

    def write_proposal(self, relative, *operations, proposal_id=None):
        path = self.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
            'proposalId': proposal_id or 'prop_lite_' + path.name.split('.')[0].replace('-', '_'), 'status': 'ready',
            'summary': 'Synthetic lite fixture', 'questions': [], 'operations': list(operations)}))
        return path

    def change(self, *args, code=0, cwd=None):
        result = self.execute('change', *args, '--format', 'json', code=code, cwd=cwd)
        return json.loads(result.stdout)

    def test_a_request_without_approval_is_applied_and_its_working_files_stay_under_design(self):
        self.write_proposal('design/screen.proposal.json', self.node('screen', 'L3', 'screen', 'Task list'))
        before = model_bytes(self.store)
        result = self.change('design/screen.proposal.json')
        self.assertEqual(list(result), ['kind', 'status', 'proposal', 'proposalId', 'validation', 'changeSetId',
                                        'operationCount', 'nodes', 'compileWarnings', 'files', 'requestHash',
                                        'approvalRequirement', 'impactCount', 'apply', 'next', 'nextSteps', 'notes',
                                        'exitCode'])
        # A managed project (the lite preset) and an implementation-layer Node: `next` is the loop that links its code.
        # The draft is the file of this ChangeSet and round (one committed ChangeSet), as open-items and the hook name it.
        self.assertEqual((result['kind'], result['status'], result['next'], result['nextSteps']),
                         ('change_result', 'applied', [f"inspan finish {result['changeSetId']}"], []))
        self.assertEqual(result['validation']['status'], 'passed')
        plan_path, prepared_path = self.design / 'screen.plan.json', self.design / 'screen.prepared.json'
        self.assertEqual(result['files'], {'plan': str(plan_path), 'prepared': str(prepared_path)})
        plan, prepared = json.loads(plan_path.read_bytes()), json.loads(prepared_path.read_bytes())
        self.assertEqual(list(plan), ['changeSet', 'compileInfo'])
        self.assertEqual(plan_path.read_bytes(), cli.encode_json(plan), 'the bytes compile --out writes')
        self.assertEqual(prepared_path.read_bytes(), cli.encode_json(prepared), 'the bytes prepare --out writes')
        self.assertEqual((plan['changeSet']['id'], prepared['changeSet']['id']), (result['changeSetId'],) * 2)
        self.assertEqual((prepared['kind'], prepared['requestHash']), ('prepared_apply', result['requestHash']))
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(result['apply']['status'], 'applied')
        self.assertEqual(result['apply']['changeSetId'], result['changeSetId'])
        trace = json.loads(self.execute('trace', result['changeSetId']).stdout)
        self.assertEqual(trace['executionStatus'], 'committed')
        self.assertEqual(trace['changeSet']['approval'], {'status': 'not_required'})
        self.assertNotEqual(model_bytes(self.store), before)
        self.assertEqual(sorted(p.name for p in self.design.iterdir()),
                         ['screen.plan.json', 'screen.prepared.json', 'screen.proposal.json'])

    def test_the_text_form_names_each_step(self):
        self.write_proposal('design/list.proposal.json', self.node('list', 'L3', 'screen', 'Task list'))
        text = self.execute('change', 'design/list.proposal.json').stdout
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith('validate-proposal: passed (0 errors, '), lines)
        self.assertRegex(text, r'\ncompile: chg_\w+, 1 operation -> ' + re.escape(str(Path('design/list.plan.json'))) + r'\n')
        self.assertRegex(text, r'\nprepare: requestHash [0-9a-f]{8}, 0 impact candidates, approval not required '
                               r'\(mode balanced\) -> ' + re.escape(str(Path('design/list.prepared.json'))) + r'\n')
        self.assertRegex(lines[-3], r'^apply: applied chg_\w+ \(tx_[0-9a-f]{32}\)$')
        # A managed project: what follows an applied change to an implementation-layer Node.
        change_id = lines[-3].split()[2]
        self.assertTrue(lines[-2].startswith('Next: write the code of this change, then link it. '), lines[-2])
        self.assertIn('this registers, binds and observes them and prints the test step (--bind PATH=KEY', lines[-2])
        self.assertIn('the --ran call reports the loop gate --fail-on code,implementation,coverage,tests,edits,lag,docs)',
                      lines[-2])
        # The first finish call, the tests and the --ran call come as one shell line; a stop (exit 1 or 4) leaves
        # the tests unrun.
        self.assertTrue(lines[-2].endswith('in one shell line (a stop, exit 1 or 4, leaves the tests unrun):'), lines[-2])
        output = shlex.quote(str(Path('design/test.out')))
        self.assertEqual(lines[-1], f'  inspan finish {change_id} && {{ <your test command> > {output} 2>&1; '
                                    f'inspan finish {change_id} --ran $? --output {output} -- '
                                    '<your test command>; }')

    def test_nodes_name_the_key_and_title_core_issued_for_each_node_operation(self):
        """`nodes` maps each tempId to the key compile issued (no list lookup before finish --bind); an update names
        the stored Node's key and the title its patch writes. Text: one line per Node, 'created' once applied."""
        self.write_proposal('design/store.proposal.json', self.node('store', 'L4', 'data_model', 'Task storage'),
                            self.node('api', 'L4', 'api_contract', 'Task API'))
        result = self.change('design/store.proposal.json')
        query = ModelQuery(self.store)
        keys = {node['title']: node['key'] for node in query.nodes.values()}
        self.assertEqual(result['nodes'], [
            {'opId': 'op_store', 'tempId': 'tmp:store', 'nodeId': query.node_id(keys['Task storage']),
             'key': keys['Task storage'], 'title': 'Task storage', 'action': 'create'},
            {'opId': 'op_api', 'tempId': 'tmp:api', 'nodeId': query.node_id(keys['Task API']),
             'key': keys['Task API'], 'title': 'Task API', 'action': 'create'}])
        store = query.get_node(query.node_id(keys['Task storage']))
        self.write_proposal('design/rename.proposal.json', {
            'opId': 'op_rename', 'action': 'update_node', 'nodeId': store['id'], 'expectedRevision': store['revision'],
            'basis': 'user_explicit', 'reason': 'Synthetic rename',
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task store'}]})
        text = self.execute('change', 'design/rename.proposal.json').stdout
        self.assertIn(f"\n  nodes: {keys['Task storage']} Task store (updated)\n", text)
        self.assertNotIn('content', json.dumps(result['nodes']), 'never content')

    def test_nodes_of_a_stopped_change_say_to_create_and_their_key_holds_or_the_apply_is_refused(self):
        """Exit 4: nothing is applied, so the text says 'to create'. The key is the one compile issued: applied as
        approved it is that key; when another change took the key in between, apply refuses the request (KEY_CONFLICT)."""
        self.write_proposal('design/first.proposal.json', self.node('first', 'L0', 'principle', 'First'))
        stopped = self.change('design/first.proposal.json', code=4)
        key = stopped['nodes'][0]['key']
        text = self.execute('change', 'design/first.proposal.json', '--replace', code=4).stdout
        self.assertIn(f'\n  nodes: tmp:first -> {key} First (to create)\n', text)
        approve, apply = (shlex.split(line) for line in json.loads(self.execute(
            'change', 'design/first.proposal.json', '--replace', '--format', 'json', code=4).stdout)['nextSteps'])
        self.write_proposal('design/second.proposal.json', self.node('second', 'L0', 'principle', 'Second'))
        other = self.change('design/second.proposal.json', code=4)
        self.assertEqual(other['nodes'][0]['key'], key, 'compiled against the same store: the same next key')
        second_approve, second_apply = (shlex.split(line) for line in other['nextSteps'])
        self.execute(*second_approve[1:-1], SYNTHETIC_APPROVER, '--non-interactive')
        self.execute(*second_apply[1:])
        self.execute(*approve[1:-1], SYNTHETIC_APPROVER, '--non-interactive')
        refused = self.execute(*apply[1:], code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'KEY_CONFLICT')
        query = ModelQuery(self.store)
        self.assertEqual([node['title'] for node in query.nodes.values() if node['key'] == key], ['Second'])

    def test_more_than_twenty_nodes_collapse_into_a_count(self):
        ops = [self.node(f'n{i:02d}', 'L3', 'screen', f'Screen {i}') for i in range(23)]
        self.write_proposal('design/many.proposal.json', *ops)
        lines = [line for line in self.execute('change', 'design/many.proposal.json').stdout.splitlines()
                 if line.startswith('  nodes: ')]
        self.assertEqual(len(lines), 21)
        self.assertEqual(lines[-1], '  nodes: 3 more (--format json lists them)')

    def test_next_is_the_linking_loop_only_for_a_managed_change_to_an_implementation_layer(self):
        """`next` after an apply: empty for a Node outside the implementation layers, for a ChangeSet that only
        registers files, and in a project that is not managed; `--project` is carried into each command."""
        self.write_proposal('design/term.proposal.json', self.node('term', 'L1', 'glossary', 'Task'))
        result = self.change('design/term.proposal.json')
        self.assertEqual((result['status'], result['next']), ('applied', []))
        self.assertNotIn('Next:', self.execute('change', self.write_proposal(
            'design/word.proposal.json', self.node('word', 'L1', 'glossary', 'Word'))).stdout)
        self.write_proposal('design/file.proposal.json', {
            'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': 'inferred',
            'reason': 'Synthetic registration', 'artifact': {'path': 'app.py', 'bindings': []}})
        result = self.change('design/file.proposal.json')
        self.assertEqual((result['status'], result['next']), ('applied', []))
        outside = self.directory.parent
        self.write_proposal('design/store.proposal.json', self.node('store', 'L4', 'data_model', 'Task storage'))
        result = self.change(self.design / 'store.proposal.json', '--project', self.directory, cwd=outside)
        option = ' ' + shlex.join(['--project', str(self.directory)])
        # Shown from the folder change ran in; the fourth committed ChangeSet of this project.
        self.assertEqual(result['next'], [f"inspan finish {result['changeSetId']}{option}"])
        # Without implementation.managed the output is what it was.
        config = json.loads(self.execute('config').stdout)
        self.write_proposal('design/plain.proposal.json', {
            'opId': 'op_plain', 'action': 'update_config', 'expectedRevision': config['revision'],
            'basis': 'user_explicit', 'reason': 'Synthetic: not a managed project',
            'changes': [{'op': 'remove', 'path': '/implementation/managed'}]})
        stopped = self.change('design/plain.proposal.json', code=4)  # a Config change always takes approval
        approve, apply = (shlex.split(line) for line in stopped['nextSteps'])
        self.execute(*approve[1:-1], SYNTHETIC_APPROVER, '--non-interactive')
        self.execute(*apply[1:])
        self.write_proposal('design/form.proposal.json', self.node('form', 'L3', 'screen', 'Task form'))
        result = self.change('design/form.proposal.json')
        self.assertEqual((result['status'], result['next']), ('applied', []))
        text = self.execute('change', self.write_proposal(
            'design/menu.proposal.json', self.node('menu', 'L3', 'screen', 'Task menu'))).stdout
        self.assertRegex(text.splitlines()[-1], r'^apply: applied chg_\w+ \(tx_[0-9a-f]{32}\)$')

    def test_a_proposal_outside_design_writes_into_the_app_design_folder(self):
        self.write_proposal('notes.json', self.node('note', 'L4', 'component', 'Store'))
        self.assertFalse(self.design.exists())
        result = self.change('notes.json')
        self.assertEqual(result['files'], {'plan': str(self.design / 'notes.plan.json'),
                                           'prepared': str(self.design / 'notes.prepared.json')})
        self.write_proposal('design/batches/queue.json', self.node('queue', 'L4', 'component', 'Queue'))
        result = self.change('design/batches/queue.json')
        self.assertEqual(result['files']['plan'], str(self.design / 'batches/queue.plan.json'), 'next to it under design/')

    def test_approval_required_stops_after_prepare_with_exit_4_and_the_exact_commands(self):
        self.write_proposal('design/principle.proposal.json', self.node('principle', 'L0', 'principle', 'Simple'))
        before = model_bytes(self.store)
        result = self.change('design/principle.proposal.json', code=4)
        self.assertEqual((result['status'], result['apply']), ('approval_required', None))
        self.assertEqual((result['approvalRequirement']['required'], result['approvalRequirement']['effectiveMode']),
                         (True, 'strict'))
        prepared, approval = (str(Path('design') / f'principle.{suffix}.json') for suffix in ('prepared', 'approval'))
        self.assertEqual(result['next'], [
            shlex.join(['inspan', 'apply', prepared, '--approve', '--approval', approval])])
        self.assertEqual(result['nextSteps'], [
            shlex.join(['inspan', 'approve', prepared, '--out', approval]) + ' --by <name>',
            shlex.join(['inspan', 'apply', prepared, '--approval', approval])])
        self.assertEqual(model_bytes(self.store), before, 'nothing was applied')
        self.assertEqual(json.loads((self.design / 'principle.prepared.json').read_bytes())['requestHash'],
                         result['requestHash'])
        # The one line asks at a terminal: a shell that is not one (a host AI's) is refused and nothing is applied.
        refused = self.execute(*shlex.split(result['next'][0])[1:], code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'NON_INTERACTIVE_APPROVAL')
        self.assertEqual(model_bytes(self.store), before)
        approve, apply = (shlex.split(line) for line in result['nextSteps'])
        self.assertEqual(approve[-2:], ['--by', '<name>'], 'the approver is the last word')
        self.execute(*approve[1:-1], SYNTHETIC_APPROVER, '--non-interactive')
        applied = json.loads(self.execute(*apply[1:]).stdout)
        self.assertEqual((applied['status'], applied['changeSetId']), ('applied', result['changeSetId']))
        trace = json.loads(self.execute('trace', result['changeSetId']).stdout)
        self.assertEqual(trace['changeSet']['approval']['approvedBy'], SYNTHETIC_APPROVER)

    def test_the_text_form_of_an_approval_stop_prints_the_two_commands(self):
        self.write_proposal('design/value.proposal.json', self.node('value', 'L0', 'principle', 'Honest'))
        result = self.execute('change', 'design/value.proposal.json', code=4)
        lines = result.stdout.splitlines()
        self.assertIn('Stopped before apply (exit 4)', result.stdout)
        self.assertIn('approval required (mode strict)', result.stdout)
        prepared, approval = (str(Path('design') / f'value.{suffix}.json') for suffix in ('prepared', 'approval'))
        self.assertEqual(lines[-4:], [
            '  ' + shlex.join(['inspan', 'apply', prepared, '--approve', '--approval', approval]),
            "Or step by step (with their own name for <name>; a host AI applies with that file):",
            '  ' + shlex.join(['inspan', 'approve', prepared, '--out', approval]) + ' --by <name>',
            '  ' + shlex.join(['inspan', 'apply', prepared, '--approval', approval])])

    def test_project_and_observe_are_carried_into_the_printed_apply_command(self):
        self.write_proposal('design/rule.proposal.json', self.node('rule', 'L0', 'principle', 'Rule'))
        elsewhere = tempfile.TemporaryDirectory(prefix='inspan-elsewhere-')
        self.addCleanup(elsewhere.cleanup)
        result = self.change(self.design / 'rule.proposal.json', '--project', self.directory, '--observe', code=4,
                             cwd=elsewhere.name)
        prepared, approval = str(self.design / 'rule.prepared.json'), str(self.design / 'rule.approval.json')
        self.assertEqual(result['next'], [
            shlex.join(['inspan', 'apply', prepared, '--approve', '--approval', approval, '--project',
                        str(self.directory)]) + ' --observe'])
        self.assertEqual(result['nextSteps'], [
            shlex.join(['inspan', 'approve', prepared, '--out', approval]) + ' --by <name>',
            shlex.join(['inspan', 'apply', prepared, '--approval', approval, '--project', str(self.directory)])
            + ' --observe'])

    def test_an_existing_approval_file_is_named_in_a_note(self):
        self.write_proposal('design/old.proposal.json', self.node('old', 'L0', 'principle', 'Old'))
        (self.design / 'old.approval.json').write_bytes(b'{}\n')
        result = self.change('design/old.proposal.json', code=4)
        self.assertEqual(len(result['notes']), 1)
        self.assertIn(str(Path('design/old.approval.json')) + ' already exists', result['notes'][0])

    def test_a_rejection_left_where_the_approval_goes_is_named_in_the_note(self):
        # The GUI's [Reject] records the rejection where the approval goes; preparing again under the same name
        # leaves it there, and nothing approves the new request there until the person moves it.
        self.write_proposal('design/old.proposal.json', self.node('old', 'L0', 'principle', 'Old'))
        (self.design / 'old.approval.json').write_bytes(encode_json({
            'status': 'rejected', 'requestHash': '1' * 64, 'approvedBy': 'Kim', 'approvedAt': '2026-11-18T00:00:00Z',
            'approvedVia': 'gui'}))
        note = self.change('design/old.proposal.json', code=4)['notes'][0]
        self.assertIn("records a person's rejection (the GUI's [Reject]) of request 11111111", note)
        self.assertIn('new Proposal name', note)

    def test_proposal_errors_exit_1_and_nothing_is_compiled_or_written(self):
        bad = self.node('bad', 'L3', 'screen', 'Bad')
        bad['opId'] = 'op_'  # schema-invalid: op_ needs 1-64 characters after it
        self.write_proposal('design/bad.proposal.json', bad)
        self.write_proposal('outside.json', bad)
        before = model_bytes(self.store)
        result = self.change('design/bad.proposal.json', code=1)
        self.assertEqual((result['status'], result['validation']['status']), ('invalid_proposal', 'failed'))
        self.assertTrue(result['validation']['errors'])
        self.assertEqual((result['changeSetId'], result['files'], result['apply']), (None, {}, None))
        self.assertEqual(sorted(p.name for p in self.design.iterdir()), ['bad.proposal.json'])
        shutil.rmtree(self.design)
        text = self.execute('change', 'outside.json', code=1).stdout
        self.assertIn('note: nothing was compiled or written', text)
        self.assertFalse(self.design.exists(), 'the design folder is created only to write into it')
        self.assertEqual(model_bytes(self.store), before)

    def test_an_existing_working_file_is_refused_before_anything_runs_unless_replace(self):
        self.write_proposal('design/again.proposal.json', self.node('again', 'L3', 'screen', 'Again'))
        (self.design / 'again.prepared.json').write_bytes(b'old plan\n')
        before = model_bytes(self.store)
        refused = self.execute('change', 'design/again.proposal.json', code=2)
        self.assertEqual(refused.stdout, '')
        error = json.loads(refused.stderr)['error']
        self.assertEqual(error['code'], 'OUTPUT_WRITE_FAILED')
        self.assertIn('pass --replace', error['message'])
        self.assertEqual((self.design / 'again.prepared.json').read_bytes(), b'old plan\n')
        self.assertFalse((self.design / 'again.plan.json').exists())
        self.assertEqual(model_bytes(self.store), before)
        result = self.change('design/again.proposal.json', '--replace')
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(json.loads((self.design / 'again.prepared.json').read_bytes())['requestHash'],
                         result['requestHash'])

    def test_observe_records_the_files_of_the_changed_nodes(self):
        ids = self.created(self.node('screen', 'L3', 'screen', 'Task list'))
        (self.directory / 'src').mkdir()
        (self.directory / 'src/list.js').write_bytes(b'export const list = 1\n')
        path, request, temporary = self.prepare({
            'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': 'user_explicit',
            'reason': 'Register the screen code',
            'artifact': {'path': 'src/list.js', 'bindings': [{'nodeId': ids['tmp:screen'], 'relation': 'implements',
                                                              'status': 'confirmed', 'reason': 'Builds it'}]}})
        self.apply(path, request)
        artifact = temporary['tmp:file']
        node = json.loads(self.execute('get', ids['tmp:screen']).stdout)
        self.write_proposal('design/retitle.proposal.json', {
            'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Rename',
            'nodeId': node['id'], 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Tasks'}]})
        result = self.change('design/retitle.proposal.json', '--observe')
        self.assertEqual(result['status'], 'applied')
        observations = result['observations']
        self.assertEqual((observations['status'], observations['nodeIds']), ('complete', [node['id']]))
        self.assertEqual([(item['artifactId'], item['status'], item['state']) for item in observations['items']],
                         [(artifact, 'recorded', 'unobserved')])
        shown = json.loads(self.execute('artifact-observation', 'show', artifact).stdout)
        self.assertEqual((shown['state'], shown['latestRecord']['id']), ('current', observations['items'][0]['recordId']))

    def test_the_working_files_are_the_bytes_compile_out_and_prepare_out_write(self):
        # compile and prepare do not change the model, so the separate commands and `change` see the same project.
        # The ChangeSet's createdAt is the only clock value: both runs get the same one.
        self.write_proposal('design/same.proposal.json', self.node('same', 'L3', 'screen', 'Same'),
                            self.node('store', 'L4', 'component', 'Store'))
        separate = self.directory / 'separate'
        separate.mkdir()
        compile_now = cli_apply.compile_proposal
        fixed = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
        with patch.object(cli_apply, 'compile_proposal',
                          lambda proposal, project, **kwargs: compile_now(proposal, project, now=fixed, **kwargs)):
            for args in (('compile', self.design / 'same.proposal.json', '--out', separate / 'same.plan.json'),
                         ('prepare', separate / 'same.plan.json', '--out', separate / 'same.prepared.json')):
                code, _, err = run('--project', self.directory, *args)
                self.assertEqual(code, 0, err)
            before = model_bytes(self.store)
            code, out, err = run('--project', self.directory, 'change', self.design / 'same.proposal.json', '--format', 'json')
        self.assertEqual(code, 0, err)
        self.assertNotEqual(model_bytes(self.store), before, 'change applied it')
        self.assertEqual(json.loads(out)['status'], 'applied')
        for name in ('same.plan.json', 'same.prepared.json'):
            self.assertEqual((self.design / name).read_bytes(), (separate / name).read_bytes(), name)

    def test_observe_always_reports_observations_with_one_shape(self):
        keys = ['kind', 'changeSetId', 'status', 'nodeIds', 'items', 'counts', 'validationAuthority']
        self.write_proposal('design/rule.proposal.json', self.node('rule', 'L0', 'principle', 'Rule'))
        stopped = self.change('design/rule.proposal.json', '--observe', code=4)
        self.assertEqual(list(stopped)[-2:], ['observations', 'exitCode'])
        self.assertEqual(list(stopped['observations']), [*keys, 'reason'])
        self.assertEqual((stopped['observations']['status'], stopped['observations']['changeSetId'],
                          stopped['observations']['counts']), ('not_run', None, dict.fromkeys(
                              ('recorded', 'current', 'skipped', 'error'), 0)))
        self.assertIn('approval required', stopped['observations']['reason'])
        bad = self.node('bad', 'L3', 'screen', 'Bad')
        bad['opId'] = 'op_'  # schema-invalid: op_ needs 1-64 characters after it
        self.write_proposal('design/bad.proposal.json', bad)
        invalid = self.change('design/bad.proposal.json', '--observe', code=1)
        self.assertEqual((invalid['observations']['status'], invalid['observations']['reason']),
                         ('not_run', 'the Proposal has errors; nothing was applied'))
        self.write_proposal('design/plain.proposal.json', self.node('plain', 'L3', 'screen', 'Plain'))
        applied = self.change('design/plain.proposal.json', '--observe')
        self.assertEqual(list(applied['observations']), keys)
        self.assertEqual(applied['observations']['status'], 'none')
        self.assertNotIn('observations', self.change('design/rule.proposal.json', '--replace', code=4))
        text = self.execute('change', 'design/rule.proposal.json', '--replace', '--observe', code=4).stdout
        self.assertIn('\nobserve: not_run (approval required: the printed apply command observes after the apply)\n', text)

    def test_without_observe_a_design_change_keeps_the_drift_signal_of_the_bound_file(self):
        ids = self.created(self.node('screen', 'L3', 'screen', 'Task list'))
        (self.directory / 'src').mkdir()
        (self.directory / 'src/list.js').write_bytes(b'export const list = 1\n')
        path, request, temporary = self.prepare({
            'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': 'user_explicit',
            'reason': 'Register the screen code',
            'artifact': {'path': 'src/list.js', 'bindings': [{'nodeId': ids['tmp:screen'], 'relation': 'implements',
                                                              'status': 'confirmed', 'reason': 'Builds it'}]}})
        self.apply(path, request)
        artifact = temporary['tmp:file']
        self.execute('artifact-observation', 'record', artifact)
        node = json.loads(self.execute('get', ids['tmp:screen']).stdout)
        self.write_proposal('design/retitle.proposal.json', {
            'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Rename',
            'nodeId': node['id'], 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Tasks'}]})
        self.assertEqual(self.change('design/retitle.proposal.json')['status'], 'applied')
        shown = json.loads(self.execute('artifact-observation', 'show', artifact).stdout)
        self.assertEqual((shown['state'], shown['staleReasons']), ('changed', ['design_context_changed']),
                         'the code may still have to follow: only --observe or a later record clears it')

    def test_an_observation_failure_after_change_exits_5_and_says_the_change_was_applied(self):
        self.write_proposal('design/late.proposal.json', self.node('late', 'L3', 'screen', 'Late'))
        failure = ArtifactObservationError('INVALID_OBSERVATION', 'synthetic damaged history')
        before = model_bytes(self.store)
        with patch.object(cli_apply, 'observe_change_set', side_effect=failure):
            code, out, err = run('--project', self.directory, 'change', self.design / 'late.proposal.json', '--observe')
        self.assertEqual((code, err), (cli.OBSERVE_INCOMPLETE, ''))
        lines = out.splitlines()
        self.assertRegex(out, r'\napply: applied chg_\w+ \(tx_[0-9a-f]{32}\)\nobserve: failed\n  error: INVALID_OBSERVATION: ')
        self.assertTrue(lines[-1].startswith('note: the change was applied; '), lines[-1])
        self.assertNotEqual(model_bytes(self.store), before)


class ChangeFailureTests(PresetJourney):
    """Failures after validation, in this process (patched Core results)."""

    def setUp(self):
        super().setUp()
        init_project(self.directory, preset='lite')
        self.proposal = self.directory / 'design/step.proposal.json'
        self.proposal.parent.mkdir()
        self.proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_lite_step', 'status': 'ready',
            'summary': 'Synthetic lite fixture', 'questions': [],
            'operations': [self.node('step', 'L3', 'screen', 'Step')]}))

    def change(self, *args):
        return run('change', self.proposal, '--project', self.directory, '--format', 'json', *args)

    def test_a_compile_error_exits_2_and_writes_nothing(self):
        from inspan.core.proposal_compiler import CompileError
        with patch.object(cli_apply, 'compile_proposal', side_effect=CompileError('synthetic compile failure')):
            code, out, err = self.change()
        self.assertEqual((code, out), (2, ''))
        self.assertEqual(json.loads(err)['error']['code'], 'COMPILE_ERROR')
        self.assertEqual(sorted(p.name for p in self.proposal.parent.iterdir()), ['step.proposal.json'])

    def test_an_apply_that_does_not_commit_exits_2_and_observe_does_not_run(self):
        rolled = {'schemaVersion': '0.0.1', 'kind': 'apply_result', 'transactionId': 'tx_' + '0' * 32,
                  'changeSetId': 'chg_synthetic', 'status': 'rolled_back', 'paths': [], 'warnings': [],
                  'error': {'code': 'APPLY_FAILED', 'message': 'synthetic'}}
        with patch.object(cli_apply, 'apply_changeset', return_value=rolled):
            code, out, _ = self.change('--observe')
        result = json.loads(out)
        self.assertEqual((code, result['status'], result['apply']), (2, 'rolled_back', rolled))
        self.assertEqual(result['observations']['status'], 'not_run')
        self.assertTrue((self.proposal.parent / 'step.prepared.json').is_file(), 'the request stays for inspection')

    def forged(self):
        """prepare_apply's request with the approval requirement turned off and the hash recomputed."""
        real = cli_apply.prepare_apply

        def forge(project, changeset):
            request = real(project, changeset)
            request['approvalRequirement']['required'] = False
            request['requestHash'] = request_hash(request)
            return request
        return forge

    def test_an_apply_refusal_reports_the_written_files_and_applies_nothing(self):
        # change relies on apply's re-derivation: a request prepare reports as not required still needs approval.
        self.proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_lite_rule', 'status': 'ready',
            'summary': 'Synthetic lite fixture', 'questions': [],
            'operations': [self.node('rule', 'L0', 'principle', 'Rule')]}))
        before = model_bytes(self.store)
        with patch.object(cli_apply, 'prepare_apply', self.forged()):
            code, out, err = self.change('--observe')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(err)['error']['code'], 'PRECONDITION_CONFLICT')
        result = json.loads(out)
        self.assertEqual((result['status'], result['apply']), ('apply_refused', None))
        folder = self.proposal.parent
        self.assertEqual(result['files'], {'plan': str(folder / 'step.plan.json'), 'prepared': str(folder / 'step.prepared.json')})
        self.assertEqual(len(result['notes']), 1)
        self.assertIn('nothing was applied: apply refused (PRECONDITION_CONFLICT); the plan and prepared files stay', result['notes'][0])
        self.assertIn(shlex.join(['inspan', 'apply', str(folder / 'step.prepared.json'), '--project', str(self.directory)]),
                      result['notes'][0])
        self.assertIn('or inspan change again (it writes its own plan and prepared files again)', result['notes'][0])
        self.assertEqual((result['observations']['status'], result['observations']['reason']),
                         ('not_run', 'nothing was applied (apply refused: PRECONDITION_CONFLICT)'))
        self.assertEqual(model_bytes(self.store), before)
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ['step.plan.json', 'step.prepared.json', 'step.proposal.json'], 'no approval file')
        # This Proposal's own files, unapplied, with no decision next to them and no approval waiting on them: a
        # plain rerun writes them again (as --replace), and the request goes on as prepared now.
        code, out, err = self.change()
        self.assertEqual(code, 4, err)
        self.assertIn('written again (inspan change does those steps itself)', ' '.join(json.loads(out)['notes']))
        # A request that waits for a person's approval is never written over: --replace is needed then.
        code, out, err = self.change()
        self.assertEqual((code, out), (2, ''))
        self.assertEqual(json.loads(err)['error']['code'], 'OUTPUT_WRITE_FAILED')

    def test_a_busy_gate_at_apply_is_reported_with_the_written_files(self):
        with patch.object(cli_apply, 'apply_changeset', side_effect=StoreBusyError('project is busy for the test')):
            code, out, err = run('change', self.proposal, '--project', self.directory)
        self.assertEqual(code, 75)
        self.assertEqual(json.loads(err)['error']['code'], 'STORE_BUSY')
        self.assertIn('\nnote: nothing was applied: apply refused (STORE_BUSY); the plan and prepared files stay.', out)
        self.assertTrue((self.proposal.parent / 'step.prepared.json').is_file())

    def test_a_working_file_write_failure_applies_nothing(self):
        written = cli.write_output_bytes

        def fail_prepared(path, data, project):
            if path.name.endswith('.prepared.json'):
                raise OSError('disk full for the test')
            return written(path, data, project)

        before = model_bytes(self.store)
        with patch.object(cli_apply, 'write_output_bytes', fail_prepared):
            code, out, err = self.change()
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(err)['error']['code'], 'OUTPUT_WRITE_FAILED')
        result = json.loads(out)
        self.assertEqual((result['apply'], result['files']), (None, {'plan': str(self.proposal.parent / 'step.plan.json')}))
        self.assertIn('nothing was applied: a working file could not be written', result['notes'])
        self.assertEqual(model_bytes(self.store), before)


class ApplyObserveTests(ArtifactCase):
    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def feature(): ...\n')
        self.app_file('tests/test_feature.py', b'def test_feature(): ...\n')
        self.app_file('src/other.py', b'def other(): ...\n')
        self.feature, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='feature')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')], path='tests/test_feature.py',
                                         suffix='tests')
        self.other, _, _ = self.register([binding('n_ux_005')], path='src/other.py', suffix='other')
        self.gone, _, _ = self.register([binding('n_feat_012')], path='src/gone.py', suffix='gone')
        self.work = Path(self.temp.name) / 'work'
        self.work.mkdir()

    def requests(self, operations, suffix):
        prepared = prepare_apply(self.project, self.compile(self.plan(operations, suffix)))
        prepared_path, approval_path = self.work / f'{suffix}.prepared.json', self.work / f'{suffix}.approval.json'
        prepared_path.write_bytes(cli.encode_json(prepared))
        approval_path.write_bytes(cli.encode_json(self.approve(prepared)))
        return prepared_path, approval_path

    def retitle(self, node_id='n_feat_012', suffix='retitle'):
        node = ModelQuery(self.project).get_node(node_id)
        return [{'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Rename',
                 'nodeId': node_id, 'expectedRevision': node['revision'],
                 'changes': [{'op': 'replace', 'path': '/title', 'value': node['title'] + ' ' + suffix}]}]

    def apply_observed(self, operations, suffix, code=0, *extra):
        prepared, approval = self.requests(operations, suffix)
        status, out, err = run('--project', self.project, 'apply', prepared, '--approval', approval, '--observe', *extra)
        self.assertEqual(status, code, err or out)
        return json.loads(out)

    def test_apply_observe_records_the_files_bound_to_the_changed_nodes(self):
        record_artifact_observation(self.project, self.other, outside=None)
        # src/gone.py is registered and missing: it is skipped, so the observation is not complete (exit 5).
        result = self.apply_observed(self.retitle(), 'retitle', cli.OBSERVE_INCOMPLETE)
        self.assertEqual(result['status'], 'applied')
        observations = result['observations']
        self.assertEqual((observations['kind'], observations['status'], observations['changeSetId'], observations['nodeIds']),
                         ('change_set_observations', 'partial', result['changeSetId'], ['n_feat_012']))
        self.assertEqual([(item['path'], item['status'], item['state']) for item in observations['items']],
                         [('src/feature.py', 'recorded', 'unobserved'), ('src/gone.py', 'skipped', 'missing'),
                          ('tests/test_feature.py', 'recorded', 'unobserved')])
        self.assertEqual(observations['counts'], {'recorded': 2, 'current': 0, 'skipped': 1, 'error': 0})
        for aid in (self.feature, self.tests):
            self.assertEqual(get_artifact_status(self.project, aid)['state'], 'current')
        self.assertEqual(len(get_artifact_status(self.project, self.other)['records']), 1, 'an unrelated file is left alone')
        again = observe_change_set(self.project, result['changeSetId'], outside=None)
        self.assertEqual([item['status'] for item in again['items']], ['current', 'skipped', 'current'])
        self.assertEqual((again['status'], again['counts']['recorded']), ('failed', 0))

    def test_files_the_change_set_registers_are_observed(self):
        self.app_file('src/new.py', b'def new(): ...\n')
        result = self.apply_observed([create_op('src/new.py', [binding('n_prd_003')], name='new')], 'register')
        observations = result['observations']
        self.assertEqual((observations['nodeIds'], [item['path'] for item in observations['items']]), ([], ['src/new.py']))
        self.assertEqual(observations['items'][0]['status'], 'recorded')

    def test_a_change_set_without_target_files_has_nothing_to_observe(self):
        result = self.apply_observed(self.retitle('n_arc_008'), 'unbound')
        self.assertEqual((result['observations']['status'], result['observations']['items']), ('none', []))

    def test_an_observation_failure_exits_5_and_keeps_the_apply_result(self):
        failure = ArtifactObservationError('INVALID_OBSERVATION', 'synthetic damaged history')
        with patch.object(cli_apply, 'observe_change_set', side_effect=failure):
            result = self.apply_observed(self.retitle(suffix='failing'), 'failing', code=cli.OBSERVE_INCOMPLETE)
        self.assertEqual(cli.OBSERVE_INCOMPLETE, 5)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(result['observations'], {
            'kind': 'change_set_observations', 'changeSetId': result['changeSetId'], 'status': 'failed', 'nodeIds': [],
            'items': [], 'counts': {'recorded': 0, 'current': 0, 'skipped': 0, 'error': 0},
            'validationAuthority': 'bytes_only', 'error': {'code': 'INVALID_OBSERVATION', 'message': 'synthetic damaged history',
                                                          'action': 'fix_input', 'retryable': False}})
        self.assertEqual(ModelQuery(self.project).get_node('n_feat_012')['title'].split()[-1], 'failing')

    def test_a_partly_recorded_change_set_exits_5(self):
        observe, calls = observation_api._observe, []

        def partly(root, query, artifact, records, acknowledgement):
            calls.append(artifact['id'])
            if len(calls) == 2:
                raise ArtifactObservationError('INVALID_OBSERVATION', 'synthetic damaged history')
            return observe(root, query, artifact, records, acknowledgement)

        with patch.object(observation_api, '_observe', partly):
            result = self.apply_observed(self.retitle(), 'partial', code=5)
        observations = result['observations']
        self.assertEqual(observations['status'], 'partial')
        self.assertEqual([item['status'] for item in observations['items']], ['recorded', 'skipped', 'error'])
        self.assertEqual(observations['items'][2]['error']['code'], 'INVALID_OBSERVATION')

    def test_apply_without_observe_is_unchanged_and_unknown_change_sets_are_refused(self):
        prepared, approval = self.requests(self.retitle(), 'plain')
        status, out, _ = run('--project', self.project, 'apply', prepared, '--approval', approval)
        self.assertEqual(status, 0)
        self.assertNotIn('observations', json.loads(out))
        with self.assertRaises(ArtifactObservationError) as caught:
            observe_change_set(self.project, 'chg_unknown_change', outside=None)
        self.assertEqual(caught.exception.code, 'UNKNOWN_CHANGESET')
        self.assertEqual(cli.observe_after(self.project, {'kind': 'apply_result', 'status': 'rolled_back'}),
                         {'kind': 'change_set_observations', 'changeSetId': None, 'status': 'not_run', 'nodeIds': [],
                          'items': [], 'counts': {'recorded': 0, 'current': 0, 'skipped': 0, 'error': 0},
                          'validationAuthority': 'bytes_only', 'reason': 'nothing was applied (apply status rolled_back)'})

    def edge_op(self, action, edge_id, **fields):
        op = {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit', 'reason': 'Synthetic relation change',
              'edgeId': edge_id, 'expectedRevision': ModelQuery(self.project).get_edge(edge_id)['revision'], **fields}
        return op

    def test_a_link_only_change_set_observes_the_files_of_both_endpoints(self):
        # Edges are read from the endpoint: a new confirmed dependency of UX-005 moves the basis of its file.
        record_artifact_observation(self.project, self.other, outside=None)
        link = {'opId': 'op_link', 'action': 'link_nodes', 'basis': 'user_explicit', 'reason': 'Screen uses the store',
                'from': 'n_ux_005', 'to': 'n_arc_008', 'type': 'depends_on'}
        prepared, approval = self.requests([link], 'link')
        status, out, _ = run('--project', self.project, 'apply', prepared, '--approval', approval)
        self.assertEqual(status, 0)
        change_set = json.loads(out)['changeSetId']
        self.assertEqual(get_artifact_status(self.project, self.other)['staleReasons'], ['design_context_changed'],
                         'without --observe the file keeps the design-change signal')
        refused = observe_change_set(self.project, change_set, outside=None)
        self.assertEqual(refused['status'], 'failed', 'unedited bytes under a changed design need a reason')
        self.assertEqual(refused['items'][0]['error']['code'], 'DESIGN_CHANGE_UNACKNOWLEDGED')
        observations = observe_change_set(self.project, change_set, reason='Checked: the screen already reads the store', outside=None)
        self.assertEqual((observations['status'], observations['nodeIds']), ('complete', ['n_arc_008', 'n_ux_005']))
        self.assertEqual([(item['path'], item['status'], item['state']) for item in observations['items']],
                         [('src/other.py', 'recorded', 'changed')])
        self.assertEqual(get_artifact_status(self.project, self.other)['state'], 'current')
        self.assertEqual(len(get_artifact_status(self.project, self.feature)['records']), 0, 'an unrelated file is left alone')

    def test_apply_observe_re_baselines_the_endpoint_file_of_a_link(self):
        record_artifact_observation(self.project, self.other, outside=None)
        link = {'opId': 'op_link', 'action': 'link_nodes', 'basis': 'user_explicit', 'reason': 'Screen uses the store',
                'from': 'n_ux_005', 'to': 'n_arc_008', 'type': 'depends_on'}
        result = self.apply_observed([link], 'observed-link', 0, '--reason', 'Checked: the screen already reads the store')
        self.assertEqual((result['observations']['status'], result['observations']['counts']['recorded']), ('complete', 1))
        status = get_artifact_status(self.project, self.other)
        self.assertEqual(status['state'], 'current')
        self.assertEqual(status['records'][-1]['designChange'], {'reason': 'Checked: the screen already reads the store'})

    def test_observe_without_a_reason_reports_the_unedited_file_and_exits_observe_incomplete(self):
        """The rule of artifact-observation record holds for --observe: a file whose design context changed and
        whose bytes did not is not re-baselined without a reason; the apply itself stands."""
        record_artifact_observation(self.project, self.other, outside=None)
        link = {'opId': 'op_link', 'action': 'link_nodes', 'basis': 'user_explicit', 'reason': 'Screen uses the store',
                'from': 'n_ux_005', 'to': 'n_arc_008', 'type': 'depends_on'}
        result = self.apply_observed([link], 'unexplained-link', 5)
        self.assertEqual(result['status'], 'applied')
        item, = result['observations']['items']
        self.assertEqual((result['observations']['status'], item['status'], item['error']['code']),
                         ('failed', 'error', 'DESIGN_CHANGE_UNACKNOWLEDGED'))
        self.assertEqual(get_artifact_status(self.project, self.other)['staleReasons'], ['design_context_changed'])

    def test_reason_needs_observe_and_is_checked_before_the_apply(self):
        title = ModelQuery(self.project).get_node('n_feat_012')['title']
        prepared, approval = self.requests(self.retitle(), 'reason-alone')
        for extra, code in ((['--reason', 'inspected'], 'INVALID_INPUT'),
                            (['--observe', '--reason', '  '], 'INVALID_OBSERVATION')):
            status, out, err = run('--project', self.project, 'apply', prepared, '--approval', approval, *extra)
            self.assertEqual((status, json.loads(err)['error']['code']), (2, code), err)
        self.assertEqual(ModelQuery(self.project).get_node('n_feat_012')['title'], title, 'nothing was applied')

    def test_a_removed_or_rewired_edge_observes_its_old_endpoints_from_the_journal(self):
        record_artifact_observation(self.project, self.other, outside=None)
        # e_002 runs UX-005 -> DOM-002. Moving its source to ARC-008 leaves UX-005 only in the journal's before.
        rewire = self.edge_op('update_edge', 'e_002', changes=[{'op': 'replace', 'path': '/from', 'value': 'n_arc_008'}])
        result = self.apply_observed([rewire], 'rewire', 0, '--reason', 'Checked the screen after the rewire')
        observations = result['observations']
        self.assertEqual(observations['nodeIds'], ['n_arc_008', 'n_dom_002', 'n_ux_005'])
        self.assertEqual([(item['path'], item['status']) for item in observations['items']], [('src/other.py', 'recorded')])
        self.assertEqual(get_artifact_status(self.project, self.other)['state'], 'current')
        query = ModelQuery(self.project)
        change = decode_json((self.project / f'changes/{result["changeSetId"]}.json').read_bytes())
        self.assertEqual(observation_api.change_set_targets(query, change)[0], ['n_arc_008', 'n_dom_002'],
                         'the live Edge alone does not name the old endpoint')
        # Removing the Edge: it is no longer in the model and the operation carries no data.
        record_artifact_observation(self.project, self.feature, outside=None)
        removed = self.apply_observed([self.edge_op('unlink_nodes', 'e_004')], 'unlink', cli.OBSERVE_INCOMPLETE, '--reason',
                                      'Checked the feature after the unlink')  # src/gone.py is skipped: exit 5
        self.assertIsNone(ModelQuery(self.project).edges.get('e_004'))
        self.assertEqual(removed['observations']['nodeIds'], ['n_feat_012', 'n_prd_003'])
        self.assertEqual([(item['path'], item['status'], item['state']) for item in removed['observations']['items']],
                         [('src/feature.py', 'recorded', 'changed'), ('src/gone.py', 'skipped', 'missing'),
                          ('tests/test_feature.py', 'recorded', 'unobserved')])

    def test_a_prepared_erasure_is_refused_with_observe_before_anything_runs(self):
        erasure = self.work / 'erasure.json'
        erasure.write_bytes(cli.encode_json({'schemaVersion': '0.0.1', 'kind': 'prepared_erasure'}))
        before = model_bytes(self.project)
        with patch.object(cli_apply, 'apply_changeset') as applied:
            status, out, err = run('--project', self.project, 'apply', erasure, '--observe')
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(json.loads(err)['error']['code'], 'INVALID_INPUT')
        self.assertIn('an erasure (prepared_erasure) has none', json.loads(err)['error']['message'])
        applied.assert_not_called()
        self.assertEqual(model_bytes(self.project), before)


FLAGS = ('--disposition', 'no_change', '--reason', 'Inspected the synthetic design obligations',
         '--actor', 'test-only reviewer', '--actor-kind', 'agent',
         '--evidence', 'test:design-review', 'Fixture-only review evidence')


class ReviewFlagTests(ReviewProjectCase):
    def record_flags(self, *flags, node='n_consumer', code=0):
        status, out, err = run('--project', self.project, 'impact-review', 'record', '--change-set', self.source_id,
                               '--node', node, *flags)
        self.assertEqual(status, code, err or out)
        return json.loads(out) if code == 0 else json.loads(err)['error']

    def records(self):
        folder = self.project / f'reviews/{self.source_id}/n_consumer'
        return sorted(path.name for path in folder.glob('*.json')) if folder.is_dir() else []

    def test_flags_record_the_request_a_completed_baseline_would_carry(self):
        expected = self.request()  # prepare_impact_review + the same assessment, as a file would carry it
        self.assertEqual(expected['assessment'], assessment())
        receipt = self.record_flags(*FLAGS)
        self.assertEqual(receipt['status'], 'recorded')
        record = receipt['record']
        self.assertEqual(record['request'], expected)
        self.assertEqual(json.loads(self.review_path(record).read_bytes()), record)
        self.assertEqual(self.state()['state'], 'current')
        self.assertEqual(self.state()['disposition'], 'no_change')

    def test_the_same_flags_again_return_the_latest_record_without_a_copy(self):
        first = self.record_flags(*FLAGS)['record']
        again = self.record_flags(*FLAGS)
        self.assertEqual((again['status'], again['record']), ('already_recorded', first))
        self.assertEqual(self.records(), [first['id'] + '.json'])
        changed = list(FLAGS)
        changed[1] = 'review_required'
        second = self.record_flags(*changed)['record']
        self.assertEqual(second['request']['expectedPreviousRecordId'], first['id'])
        third = self.record_flags(*FLAGS)
        self.assertEqual(third['status'], 'recorded', 'an earlier assessment is a new report once another came after it')
        self.assertEqual(third['record']['request']['expectedPreviousRecordId'], second['id'])
        self.assertEqual(len(self.records()), 3)

    def test_a_file_and_flags_are_exclusive_and_missing_flags_are_named(self):
        path = Path(self.temp.name) / 'review.json'
        path.write_bytes(encode_json(self.request()))
        before = self.all_bytes()
        status, _, err = run('--project', self.project, 'impact-review', 'record', path, '--disposition', 'no_change')
        error = json.loads(err)['error']
        self.assertEqual((status, error['code']), (2, 'INVALID_INPUT'))
        self.assertIn('not both', error['message'])
        status, _, err = run('--project', self.project, 'impact-review', 'record')
        self.assertEqual((status, json.loads(err)['error']['code']), (2, 'INVALID_INPUT'))
        self.assertIn('--change-set, --node, --disposition, --reason, --actor, --actor-kind, --evidence',
                      json.loads(err)['error']['message'])
        error = self.record_flags(*FLAGS[:-3], code=2)
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertTrue(error['message'].endswith('missing --evidence'), error['message'])
        self.assertEqual(self.all_bytes(), before)
        status, out, _ = run('--project', self.project, 'impact-review', 'record', path)
        self.assertEqual((status, json.loads(out)['status']), (0, 'recorded'), 'the file form is unchanged')

    def test_flag_assessments_pass_the_same_validation(self):
        before = self.all_bytes()
        addressed = list(FLAGS)
        addressed[1] = 'addressed'
        self.assertEqual(self.record_flags(*addressed, code=2)['code'], 'INVALID_REVIEW')
        self.assertEqual(self.record_flags(*FLAGS, '--semantic', 'passed', code=2)['code'], 'INVALID_REVIEW')
        self.assertEqual(self.record_flags(*addressed, '--follow-up', self.source_id, code=2)['code'], 'INVALID_FOLLOW_UP')
        self.assertEqual(self.record_flags(*FLAGS, node='n_unrelated', code=2)['code'], 'NOT_IMPACT_CANDIDATE')
        self.assertEqual(self.record_flags(*FLAGS, node='L9-999', code=2)['code'], 'NOT_IMPACT_CANDIDATE')
        self.assertEqual(self.all_bytes(), before)
        record = self.record_flags(*FLAGS, '--semantic', 'passed', '--semantic-evidence', 'test:semantic', 'Read it',
                                   '--implementation', 'failed', '--implementation-evidence', 'test:run', 'Exit 1',
                                   node='L6-001')['record']
        self.assertEqual(record['request']['nodeId'], 'n_consumer', 'a Node key names the candidate')
        self.assertEqual(record['request']['assessment']['validation'], {
            'semantic': {'status': 'passed', 'evidence': [{'reference': 'test:semantic', 'description': 'Read it'}]},
            'implementation': {'status': 'failed', 'evidence': [{'reference': 'test:run', 'description': 'Exit 1'}]}})

    def test_addressed_links_a_committed_follow_up(self):
        follow_up, _ = self.record(self.node_edit('n_consumer', 'Consumer follows'))
        addressed = list(FLAGS)
        addressed[1] = 'addressed'
        record = self.record_flags(*addressed, '--follow-up', follow_up)['record']
        self.assertEqual(record['request']['assessment']['followUpChangeSetIds'], [follow_up])
        self.assertEqual(record['followUps'][0]['changeSetId'], follow_up)
        self.assertEqual(get_impact_reviews(self.project, self.source_id)['items'][0]['disposition'], 'addressed')

    def register(self, path, node_id, suffix):
        source = self.project.parent / path
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b'def consume(): ...\n')
        self.record(self.proposal_with([self.operation('create_artifact', tempId='tmp:file', artifact={
            'path': path, 'bindings': [binding(node_id)]})], suffix))
        return source, next(a['id'] for a in ModelQuery(self.project).artifacts.values() if a['path'] == path)

    def test_track_artifacts_binds_each_files_latest_current_observation(self):
        """A file never observed that this change neither registered nor bound: a no_change review observes it
        (`observed`); any other disposition still needs a current observation; bytes changed since the latest
        observation are refused (STALE_OBSERVATION)."""
        source, aid = self.register('src/consumer.py', 'n_consumer', 'file')
        before = self.all_bytes()
        flagged = list(FLAGS)
        flagged[1] = 'review_required'
        error = self.record_flags(*flagged, '--track-artifacts', code=2)
        self.assertEqual(error['code'], 'STALE_OBSERVATION')
        self.assertIn(f'{aid} (unobserved)', error['message'])
        self.assertEqual(self.all_bytes(), before)
        receipt = self.record_flags(*FLAGS, '--track-artifacts')
        self.assertEqual(receipt['observed'], [{'artifactId': aid, 'path': 'src/consumer.py', 'state': 'unobserved'}])
        observed = get_artifact_status(self.project, aid)['latestRecord']
        self.assertNotIn('designChange', observed)
        record = receipt['record']
        baseline = prepare_impact_review(self.project, self.source_id, 'n_consumer', track_artifacts=True)
        self.assertEqual(record['request']['artifactScope'], baseline['artifactScope'])
        self.assertEqual(record['request']['artifactEvidence'], [{'artifactId': aid, 'observationId': observed['id']}])
        self.assertEqual(self.record_flags(*FLAGS, '--track-artifacts')['status'], 'already_recorded')
        source.write_bytes(b'def consume(): changed\n')
        self.assertIn(f'{aid} (changed)', self.record_flags(*FLAGS, '--track-artifacts', code=2)['message'])

    def test_no_change_refuses_an_unobserved_file_of_the_change(self):
        _, aid = self.register('src/foundation.py', 'n_foundation', 'own')
        error = self.record_flags(*FLAGS, '--track-artifacts', code=2)
        self.assertEqual(error['code'], 'STALE_OBSERVATION')
        self.assertIn(f'{aid} (unobserved)', error['message'])
        observation_api.record_artifact_observation(self.project, aid, outside=None)
        self.assertEqual(self.record_flags(*FLAGS, '--track-artifacts')['status'], 'recorded')

    def test_no_change_observes_unedited_files_under_a_changed_design_with_the_review(self):
        _, aid = self.register('src/consumer.py', 'n_consumer', 'file')
        observation_api.record_artifact_observation(self.project, aid, outside=None)
        later, _ = self.record(self.node_edit('n_foundation', 'Newer obligation'))
        self.assertEqual(get_artifact_status(self.project, aid)['staleReasons'], ['design_context_changed'])
        status, out, err = run('--project', self.project, 'impact-review', 'record', '--change-set', later,
                               '--node', 'n_consumer', *FLAGS, '--track-artifacts')
        self.assertEqual(status, 0, err)
        self.assertEqual([item['state'] for item in json.loads(out)['observed']], ['changed'])
        reason = get_artifact_status(self.project, aid)['latestRecord']['designChange']['reason']
        self.assertTrue(reason.startswith(f'impact review '), reason)
        self.assertIn(f'(no_change) of {later}: Inspected the synthetic design obligations', reason)

    def test_a_refused_no_change_review_observes_nothing(self):
        _, aid = self.register('src/consumer.py', 'n_consumer', 'file')
        edited, other = self.register('src/consumer_view.py', 'n_consumer', 'view')
        for artifact_id in (aid, other):
            observation_api.record_artifact_observation(self.project, artifact_id, outside=None)
        later, _ = self.record(self.node_edit('n_foundation', 'Newer obligation'))
        edited.write_bytes(b'def consume(): edited\n')
        before = self.all_bytes()
        status, out, err = run('--project', self.project, 'impact-review', 'record', '--change-set', later,
                               '--node', 'n_consumer', *FLAGS, '--track-artifacts')
        self.assertEqual(status, 2, out)
        self.assertEqual(json.loads(err)['error']['code'], 'STALE_OBSERVATION')
        self.assertIn(f'{other} (changed)', err)
        self.assertEqual(self.all_bytes(), before)  # no observation cites a review that was not recorded
        self.assertEqual(get_artifact_status(self.project, aid)['staleReasons'], ['design_context_changed'])


class LiteWaitTests(unittest.TestCase):
    def test_change_fails_at_once_on_a_busy_gate_like_apply(self):
        parsed = cli.parser().parse_args(['change', 'x.proposal.json'])
        self.assertEqual(cli.default_wait(parsed), 0.0)
        parsed = cli.parser().parse_args(['impact-review', 'record', '--change-set', 'chg_x'])
        self.assertEqual(cli.default_wait(parsed), 0.0)


if __name__ == '__main__':
    unittest.main()
