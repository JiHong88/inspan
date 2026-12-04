"""Duplicate Node keys after a Git merge: rekey repair, the merge guard and keyScheme.

Two branches each create a Node in one layer and both get the next key. Git merges the files
cleanly and every Core write then fails on the duplicate key. These cases reproduce that with
real Git (tests/git_support.py), then recover through `inspan repair`: the Node created later
(journal createdAt, then Node ID) gets a new key and keeps the old one in keyAliases. The guard
(`inspan guard install`, `inspan hook git-post-merge`, `inspan guard ci`, `validate --fail-on`) only
reads the store and installs nothing silently.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from git_support import GitFixture
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core import model_repair
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply
from inspan.core.erasure import prepare_erasure
from inspan.code.merge_guard import CI_PATH, ci_snippet, hook_command, hook_script, install_guard
from inspan.core.project import MERGE_GATE
from inspan.report.open_items import fail_on_categories
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import byte_hash, decode_json, transaction_index
from inspan.core.node_trash import reserved_node_keys
from inspan.core.proposal_compiler import CompileError, compile_proposal, issue_key, key_scheme, new_id
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import naming_repairs, repair_files, validate_project
from test_repair_engine import plain_names
from inspan.core.validate_proposal import check_proposal

ROOT = Path(__file__).resolve().parents[1]
# new_id('n', proposal, 'op_create'): ALPHA's Node ID sorts after BETA's, so a test that creates
# ALPHA first proves creation time, not the ID, decides which Node keeps the key.
ALPHA, BETA, GAMMA = 'prop_rule_alpha', 'prop_rule_beta', 'prop_rule_gamma'
EARLY, LATE, LATER = '2026-11-02T00:00:00Z', '2026-11-03T00:00:00Z', '2026-11-04T00:00:00Z'


class MergeCase(GitFixture, unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-rekey-')
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name).resolve() / 'app'
        self.app.mkdir()
        self.init_store()
        self.project = self.app / '.inspan'
        self.init_git(self.app)
        # The derived cache differs per branch; tracking it makes every such merge conflict (git-integration.md).
        (self.app / '.gitignore').write_text('.inspan.lock\n.inspan/cache/\n', encoding='utf-8')
        self.commit('init')
        self.base = self.create('prop_rule_base', 'Base rule', '2026-11-01T00:00:00Z')
        self.commit('base rule')

    def init_store(self, *args):
        code, out, _ = self.run_cli('init', self.app, '--mode', 'autonomous', *args)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def store_cli(self, *args):
        return self.run_cli('--project', self.project, *args)

    def commit(self, message):
        self.git('add', '--all')
        self.git('commit', '-m', message)

    def approval(self, prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-human',
                'approvedAt': '2026-11-07T00:00:00Z', 'approvedVia': 'interactive_tty'}

    def apply(self, prepared, at=None):
        if at is None:
            result = apply_changeset(self.project, prepared, self.approval(prepared))
        else:
            # The journal's createdAt (second-precise) is the creation time a key clash is ordered by.
            with patch('inspan.core.apply_engine.timestamp', return_value=at):
                result = apply_changeset(self.project, prepared, self.approval(prepared))
        self.assertEqual(result['status'], 'applied', result)
        return result

    def proposal(self, proposal_id, *operations):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
                'summary': 'Rekey fixture', 'questions': [],
                'operations': [dict(op, basis='user_explicit', reason='Rekey fixture') for op in operations]}

    def propose(self, proposal_id, *operations, at=None):
        change, info = compile_proposal(self.proposal(proposal_id, *operations), self.project)
        return self.apply(prepare_apply(self.project, change), at), info

    def create_op(self, title, layer='L1', node_type='glossary'):
        return {'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:rule',
                'node': {'layer': layer, 'type': node_type, 'title': title, 'content': {'description': f'About {title}'}}}

    def create(self, proposal_id, title, at=None):
        _, info = self.propose(proposal_id, self.create_op(title), at=at)
        return info['temporaryIds']['tmp:rule']

    def branch(self, name, proposal_id, title, at):
        self.git('checkout', 'main')
        self.git('checkout', '-b', name)
        node_id = self.create(proposal_id, title, at)
        self.commit(title)
        self.git('checkout', 'main')
        return node_id

    def merge(self, *branches):
        for name in branches:
            self.git('merge', '--no-edit', name)

    def merged(self, early=ALPHA, late=BETA, at=(EARLY, LATE)):
        """Branch a creates `early` at at[0], branch b `late` at at[1], both from main; merge a, then b."""
        first = self.branch('a', early, 'Rule A', at[0])
        second = self.branch('b', late, 'Rule B', at[1])
        self.merge('a', 'b')
        return first, second

    def path(self, node_id):
        return f'model/nodes/{node_id}.json'

    def read(self, node_id):
        return decode_json((self.project / self.path(node_id)).read_bytes())

    def file_hash(self, node_id):
        return byte_hash((self.project / self.path(node_id)).read_bytes())

    def records(self):
        return {item['path']: item for item in check_repairs(self.project)['records']}

    def snapshot(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes() for p in self.project.rglob('*')
                if p.is_file() and 'cache' not in p.relative_to(self.project).parts}

    def rekey(self):
        """Prepare and apply `inspan repair --all`; return the prepared request."""
        prepared = prepare_restore(self.project, all_records=True)
        self.apply(prepared)
        return prepared

    def assert_valid(self):
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')


class MergeRecoveryTests(MergeCase):
    def test_a_clean_merge_of_two_creates_blocks_core_writes_until_the_later_node_is_rekeyed(self):
        alpha, beta = self.merged()
        self.assertGreater(alpha, beta)  # by ID beta would keep the key; it was created later
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual((self.read(alpha)['key'], self.read(beta)['key']), ('DOM-002', 'DOM-002'))
        self.assertEqual(validate_project(self.project, quiet=True)[0], ['duplicate node key: DOM-002'])
        code, out, _ = self.store_cli('validate')
        self.assertEqual((code, json.loads(out)['status']), (1, 'failed'))
        with self.assertRaises(CompileError) as caught:
            compile_proposal(self.proposal(GAMMA, self.create_op('Rule C')), self.project)
        self.assertIn('duplicate node key DOM-002', str(caught.exception))

        kept_bytes = (self.project / self.path(alpha)).read_bytes()
        prepared = self.rekey()
        self.assert_valid()
        self.assertEqual((self.project / self.path(alpha)).read_bytes(), kept_bytes)
        after = self.read(beta)
        self.assertEqual((after['key'], after['keyAliases'], after['revision']), ('DOM-003', ['DOM-002'], 2))
        self.assertEqual({k: v for k, v in after.items() if k not in ('key', 'keyAliases', 'revision')},
                         {k: v for k, v in self.branch_value(beta).items() if k not in ('key', 'revision')})
        (repair,) = prepared['repairs']
        self.assertEqual((repair['path'], repair['source'], repair['state'], repair['cause']),
                         (self.path(beta), 'rekey', 'journaled', 'duplicate_key'))
        self.assertEqual(repair['rekey'], {'from': 'DOM-002', 'to': 'DOM-003', 'keptPaths': [self.path(alpha)]})
        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], ['node.repair'])
        (op,) = prepared['changeSet']['operations']
        self.assertEqual((op['action'], op['source'], op['targetId']), ('repair', 'rekey', beta))
        self.assertNotIn('sourceTransactionId', op)
        self.assertEqual(prepared['impacts'], [])

        # Core writes work again, the commit merges, and the old key is never issued again.
        gamma = self.create(GAMMA, 'Rule C')
        self.assertEqual(self.read(gamma)['key'], 'DOM-004')
        self.commit('repair the merge')
        self.assertEqual(self.git('status', '--porcelain'), '')

    def branch_value(self, node_id):
        return json.loads(self.git('show', f'b:.inspan/{self.path(node_id)}'))

    def test_the_check_names_the_kept_holder_and_the_rekey_route(self):
        alpha, beta = self.merged()
        before = self.snapshot()
        records = self.records()
        self.assertEqual(set(records), {self.path(alpha), self.path(beta)})
        later, kept = records[self.path(beta)], records[self.path(alpha)]
        self.assertEqual((later['state'], later['cause']), ('journaled', 'duplicate_key'))
        self.assertEqual(later['routes']['rekey'], {'available': True, 'key': 'DOM-002', 'keptPaths': [self.path(alpha)]})
        self.assertEqual(later['routes']['journal'], {'available': False, 'reason': 'the file already equals the journal'})
        # A rewrite of the later holder gets a new key too (RefusalTests.test_a_rewrite_of_a_later_holder_gets_a_new_key).
        self.assertEqual(later['routes']['proposal'], {'available': True})
        out_file = model_repair.prepared_file([model_repair.record_key(later)])
        self.assertTrue(out_file.startswith('design/repair-') and out_file.endswith('.prepared.json'), out_file)
        with naming_repairs(self.project):  # printed under this app's design/ (validate.printed_design_path)
            out_file = model_repair.prepared_file([model_repair.record_key(later)])
        self.assertIn(f'inspan repair {self.path(beta)} --out {shlex.quote(out_file)}', later['commands'])
        self.assertIn(f'inspan repair --draft-out repair.proposal.json {self.path(beta)}', later['commands'])
        self.assertIn('reads by DOM-002 find the kept Node and search lists both', later['hint'])
        self.assertTrue(model_repair.first_holder(kept))
        self.assertFalse(model_repair.first_holder(later))
        self.assertIn('keyAliases', later['hint'])
        for route in ('journal', 'proposal', 'rekey'):
            self.assertFalse(kept['routes'][route]['available'])
            self.assertTrue(kept['routes'][route]['reason'].startswith('not broken: it keeps key DOM-002 as the '
                                                                       'first-created holder'))
        self.assertFalse(model_repair.needs_repair(kept))
        code, out, _ = self.store_cli('repair', '--check')
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['commands'], [f'inspan repair --all --out {shlex.quote(out_file)}',
                                                       'inspan repair --draft-out repair.proposal.json --all'])
        self.assertEqual(self.snapshot(), before)

    def test_repair_by_the_shared_key_names_the_later_holder(self):
        alpha, beta = self.merged()
        prepared = prepare_restore(self.project, ['DOM-002'])
        self.assertEqual([(op['path'], op['source']) for op in prepared['changeSet']['operations']],
                         [(self.path(beta), 'rekey')])
        self.assertTrue(prepared['changeSet']['trigger']['reason'].startswith(
            'Rekey 1 Node(s) sharing a key with an earlier-created Node: ' + self.path(beta)))

    def test_creation_time_decides_who_keeps_the_key_whatever_the_merge_order(self):
        alpha, beta = self.merged(at=(LATE, EARLY))  # branch a's Node is the later one now
        self.assertTrue(self.records()[self.path(beta)]['routes']['rekey']['available'] is False)
        self.rekey()
        self.assertEqual((self.read(beta)['key'], self.read(alpha)['key']), ('DOM-002', 'DOM-003'))
        self.assertEqual(self.read(alpha)['keyAliases'], ['DOM-002'])
        self.assert_valid()

    def test_creations_in_one_second_keep_the_key_on_the_smaller_node_id(self):
        alpha, beta = self.merged(at=(EARLY, EARLY))
        self.assertGreater(alpha, beta)
        self.assertEqual(self.records()[self.path(alpha)]['routes']['rekey']['keptPaths'], [self.path(beta)])
        self.rekey()
        self.assertEqual((self.read(beta)['key'], self.read(alpha)['key']), ('DOM-002', 'DOM-003'))

    def test_a_holder_the_journal_never_created_keeps_the_key_first(self):
        # A Node in the store before its first journaled write (a baseline: placed by hand, then updated by Core)
        # predates every journaled create, even one with an earlier time.
        self.git('checkout', '-b', 'a')
        baseline = 'n_handplaced_rule'
        document = dict(self.read(self.base), id=baseline, key='DOM-002', title='Hand-placed rule')
        (self.project / self.path(baseline)).write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        self.propose('prop_update_baseline', {'opId': 'op_update', 'action': 'update_node', 'nodeId': baseline,
                                              'expectedRevision': document['revision'],
                                              'changes': [{'op': 'replace', 'path': '/title', 'value': 'Baseline rule'}]},
                     at=LATE)
        writes, _ = model_repair.journal_writes(transaction_index(self.project))
        self.assertIsNone(model_repair.creation(writes, self.path(baseline)))  # its first write has a before
        self.commit('baseline')
        beta = self.branch('b', BETA, 'Rule B', EARLY)  # created earlier than the baseline's first write
        self.merge('a', 'b')
        records = self.records()
        self.assertEqual(records[self.path(baseline)]['state'], 'journaled')
        self.assertTrue(model_repair.first_holder(records[self.path(baseline)]))
        self.assertEqual(records[self.path(beta)]['routes']['rekey']['keptPaths'], [self.path(baseline)])
        prepared = self.rekey()
        self.assertEqual([item['path'] for item in prepared['repairs']], [self.path(beta)])
        self.assert_valid()
        self.assertEqual((self.read(baseline)['key'], self.read(beta)['key']), ('DOM-002', 'DOM-003'))

    def test_three_branches_rekey_every_later_holder_in_one_changeset(self):
        alpha = self.branch('a', ALPHA, 'Rule A', EARLY)
        beta = self.branch('b', BETA, 'Rule B', LATE)
        gamma = self.branch('c', GAMMA, 'Rule C', LATER)
        self.merge('a', 'b', 'c')
        self.assertEqual(set(validate_project(self.project, quiet=True)[0]), {'duplicate node key: DOM-002'})
        records = self.records()
        for later in (beta, gamma):
            self.assertEqual(records[self.path(later)]['routes']['rekey']['keptPaths'], [self.path(alpha)])
        prepared = self.rekey()
        self.assert_valid()
        # New keys follow the paths, as every repair request lists its records.
        self.assertEqual([item['path'] for item in prepared['repairs']], sorted([self.path(beta), self.path(gamma)]))
        issued = {item['path']: item['rekey']['to'] for item in prepared['repairs']}
        self.assertEqual(sorted(issued.values()), ['DOM-003', 'DOM-004'])
        self.assertEqual(issued[min(issued)], 'DOM-003')
        for later in (beta, gamma):
            self.assertEqual(self.read(later)['keyAliases'], ['DOM-002'])
        self.assertEqual(self.read(alpha)['key'], 'DOM-002')

    def test_the_reserved_keys_are_read_once_per_request_however_many_nodes_are_rekeyed(self):
        alpha = self.branch('a', ALPHA, 'Rule A', EARLY)
        self.branch('b', BETA, 'Rule B', LATE)
        self.branch('c', GAMMA, 'Rule C', LATER)
        self.branch('d', 'prop_rule_delta', 'Rule D', '2026-11-05T00:00:00Z')
        self.merge('a', 'b', 'c', 'd')
        from inspan.core import apply_engine
        with patch.object(apply_engine, 'reserved_node_keys', wraps=reserved_node_keys) as counted:
            prepared = prepare_restore(self.project, all_records=True)
            self.assertEqual(len(prepared['repairs']), 3)
            self.assertEqual(counted.call_count, 1)  # not once per rekey operation
            counted.reset_mock()
            self.apply(prepared)
            self.assertEqual(counted.call_count, 1)  # Apply rebuilds the check once under its gate
        self.assert_valid()
        self.assertEqual(self.read(alpha)['key'], 'DOM-002')

    def test_a_repair_proposal_rekeys_through_compile(self):
        alpha, beta = self.merged()
        before = self.snapshot()
        proposal, report = draft_repair_proposal(self.project, all_records=True)
        self.assertEqual(self.snapshot(), before)
        (op,) = proposal['operations']
        self.assertEqual({k: op[k] for k in ('action', 'path', 'basis')},
                         {'action': 'rekey_node', 'path': self.path(beta), 'basis': 'source_explicit'})
        self.assertNotIn('node', op)
        self.assertTrue(proposal['summary'].startswith('Rekey 1 broken record(s)'))
        self.assertEqual([q['blocking'] for q in proposal['questions']], [False])
        (target,) = report['targets']
        self.assertEqual(target['rekey'], {'from': 'DOM-002', 'keptPaths': [self.path(alpha)]})
        self.assertEqual(check_proposal(proposal, self.project)['status'], 'passed')
        change, _ = compile_proposal(proposal, self.project)
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['repairs'][0]['rekey']['to'], 'DOM-003')
        lines = cli.describe_request(prepared)
        self.assertIn(f'    REKEY DOM-002 -> DOM-003 (DOM-002 stays a keyAlias; kept on {self.path(alpha)})', lines)
        self.assertTrue(any(line.startswith('repairs (1): new keys for Nodes that share a key') for line in lines))
        self.apply(prepared)
        self.assert_valid()
        self.assertEqual(self.read(beta)['keyAliases'], ['DOM-002'])


class EditedHolderTests(MergeCase):
    """A holder of the shared key edited outside Core (users may edit by hand) still takes part in the clash
    when its last journaled write has that key: the edit did not make the clash."""

    def edit(self, node_id, **fields):
        document = self.read(node_id)
        document.update(fields)
        (self.project / self.path(node_id)).write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')

    def hook_lines(self):
        code, out, _ = self.run_cli('hook', 'git-post-merge', '--project', self.app)
        self.assertEqual(code, 0)
        return out.splitlines()

    def test_an_edited_later_holder_is_rekeyed_from_its_journaled_version(self):
        alpha, beta = self.merged()
        self.edit(beta, summary='Edited by hand')
        before = self.snapshot()
        records = self.records()
        later, kept = records[self.path(beta)], records[self.path(alpha)]
        self.assertEqual(later['state'], 'edited')
        self.assertEqual(later['routes']['rekey'], {'available': True, 'key': 'DOM-002', 'keptPaths': [self.path(alpha)]})
        self.assertFalse(later['routes']['journal']['available'])
        self.assertTrue(later['routes']['journal']['reason'].startswith('restoring keeps the journaled key DOM-002'))
        self.assertTrue(later['routes']['proposal']['available'])
        self.assertEqual(later['droppedEdits'], ['/summary'])
        self.assertIn('the rekey restores the journaled version and drops the outside edits to /summary', later['hint'])
        self.assertTrue(model_repair.first_holder(kept))
        report = check_repairs(self.project)
        self.assertEqual(plain_names(report['commands']), ['inspan repair --all --out repair.prepared.json',
                                                           'inspan repair --draft-out repair.proposal.json --all'])
        self.assertIn(f'  DOM-002: {self.path(beta)} (gets a new key), {self.path(alpha)} (keeps it: created first)',
                      self.hook_lines())
        self.assertEqual(self.snapshot(), before)

        prepared = prepare_restore(self.project, all_records=True)
        (repair,) = prepared['repairs']
        self.assertEqual((repair['source'], repair['state'], repair['droppedEdits']), ('rekey', 'edited', ['/summary']))
        self.assertTrue(any('drops the outside edits to /summary' in w for w in prepared['warnings']))
        self.assertTrue(any(line.startswith('repairs (1): replaces bytes edited outside Core')
                            for line in cli.describe_request(prepared)))
        self.apply(prepared)
        self.assert_valid()
        after = self.read(beta)
        self.assertEqual((after['key'], after['keyAliases']), ('DOM-003', ['DOM-002']))
        self.assertNotIn('summary', after)

    def test_a_rewrite_keeps_the_outside_edits_of_a_later_holder_and_gives_it_a_new_key(self):
        alpha, beta = self.merged()
        self.edit(beta, summary='Edited by hand')
        proposal, report = draft_repair_proposal(self.project, all_records=True)
        (op,) = proposal['operations']
        self.assertEqual(op['action'], 'rekey_node')
        self.assertEqual(report['targets'][0]['droppedEdits'], ['/summary'])
        (question,) = proposal['questions']
        self.assertIn("drops these edits. To keep them, replace op_repair_001 with a replace_node", question['text'])
        current = self.read(beta)
        op = {'opId': 'op_repair_001', 'action': 'replace_node', 'path': self.path(beta),
              'baseFileHash': self.file_hash(beta), 'basis': 'source_explicit', 'reason': 'Keep the hand edit',
              'node': {field: current[field] for field in ('layer', 'type', 'title', 'summary', 'content')}}
        proposal['operations'] = [op]
        self.assertEqual(check_proposal(proposal, self.project)['status'], 'passed')
        change, _ = compile_proposal(proposal, self.project)
        self.apply(prepare_apply(self.project, change))
        self.assert_valid()
        after = self.read(beta)
        self.assertEqual((after['key'], after['keyAliases'], after['summary']), ('DOM-003', ['DOM-002'], 'Edited by hand'))

    def test_an_edited_kept_holder_keeps_its_key_and_its_edit(self):
        alpha, beta = self.merged()
        self.edit(alpha, summary='Edited by hand')
        edited = (self.project / self.path(alpha)).read_bytes()
        records = self.records()
        kept, later = records[self.path(alpha)], records[self.path(beta)]
        self.assertEqual(kept['state'], 'edited')
        self.assertTrue(model_repair.first_holder(kept))
        self.assertFalse(model_repair.needs_repair(kept))
        self.assertTrue(later['routes']['rekey']['available'])
        # The hook lists holders in path order, as inspan repair --check does.
        holders = sorted([f'{self.path(alpha)} (keeps it: created first)', f'{self.path(beta)} (gets a new key)'])
        self.assertIn('  DOM-002: ' + ', '.join(holders), self.hook_lines())
        self.assertEqual(plain_names(check_repairs(self.project)['commands'][0]), 'inspan repair --all --out repair.prepared.json')
        prepared = self.rekey()
        self.assertEqual([item['path'] for item in prepared['repairs']], [self.path(beta)])
        self.assert_valid()
        self.assertEqual((self.project / self.path(alpha)).read_bytes(), edited)
        self.assertEqual((self.read(alpha)['key'], self.read(beta)['key']), ('DOM-002', 'DOM-003'))

    def test_a_three_way_clash_with_an_edited_middle_holder_rekeys_both_later_ones(self):
        alpha = self.branch('a', ALPHA, 'Rule A', EARLY)
        beta = self.branch('b', BETA, 'Rule B', LATE)
        gamma = self.branch('c', GAMMA, 'Rule C', LATER)
        self.merge('a', 'b', 'c')
        self.edit(beta, title='Rule B, edited')
        records = self.records()
        self.assertEqual(records[self.path(beta)]['state'], 'edited')
        for later in (beta, gamma):
            self.assertEqual(records[self.path(later)]['routes']['rekey']['keptPaths'], [self.path(alpha)])
        prepared = self.rekey()
        self.assert_valid()
        self.assertEqual({item['path']: item['source'] for item in prepared['repairs']},
                         {self.path(beta): 'rekey', self.path(gamma): 'rekey'})
        self.assertEqual(sorted([self.read(beta)['key'], self.read(gamma)['key']]), ['DOM-003', 'DOM-004'])
        self.assertEqual(self.read(beta)['title'], 'Rule B')
        self.assertEqual(self.read(alpha)['key'], 'DOM-002')

    def test_a_node_edited_to_another_nodes_key_is_still_restored_and_the_other_kept(self):
        # Not a journaled clash: the edit made it, so restoring the edited Node's journaled key repairs it.
        alpha = self.create(ALPHA, 'Rule A', EARLY)
        self.edit(alpha, key='DOM-001')
        records = self.records()
        culprit, partner = records[self.path(alpha)], records[self.path(self.base)]
        self.assertEqual(culprit['routes']['rekey']['available'], False)
        self.assertTrue(culprit['routes']['journal']['available'])
        self.assertFalse(model_repair.needs_repair(partner))
        self.assertFalse(model_repair.first_holder(partner))
        self.assertIn(f'{self.path(self.base)} (keeps it: another holder is repaired)', ' '.join(self.hook_lines()))
        self.rekey()
        self.assert_valid()
        self.assertEqual(self.read(alpha)['key'], 'DOM-002')

    def test_a_reformatted_later_holder_is_rekeyed(self):
        alpha, beta = self.merged()
        path = self.project / self.path(beta)
        path.write_text(json.dumps(json.loads(path.read_text(encoding='utf-8')), indent=4) + '\n', encoding='utf-8')
        self.assertEqual(self.records()[self.path(beta)]['state'], 'edited')
        prepared = self.rekey()
        self.assertEqual(prepared['repairs'][0]['source'], 'rekey')
        self.assertNotIn('droppedEdits', prepared['repairs'][0])
        self.assert_valid()
        self.assertEqual((self.read(beta)['key'], self.read(beta)['keyAliases']), ('DOM-003', ['DOM-002']))


class AliasReadTests(MergeCase):
    def setUp(self):
        super().setUp()
        self.alpha, self.beta = self.merged()
        self.rekey()

    def get(self, ref):
        code, out, err = self.store_cli('get', ref)
        return code, (json.loads(out) if code == 0 else json.loads(err)['error'])

    def test_the_old_key_reads_the_kept_node_and_the_new_key_the_rekeyed_one(self):
        self.assertEqual(self.get('DOM-002')[1]['id'], self.alpha)
        self.assertEqual(self.get('DOM-003')[1]['id'], self.beta)
        code, out, _ = self.store_cli('references', 'DOM-002')
        self.assertEqual((code, json.loads(out)['nodeId']), (0, self.alpha))
        code, out, _ = self.store_cli('search', 'DOM-002')
        self.assertEqual([node['id'] for node in json.loads(out)], [self.alpha, self.beta])

    def test_a_read_by_the_shared_key_says_it_is_also_the_rekeyed_nodes_former_key(self):
        expected = {'code': 'KEY_ALIAS_SHARED', 'key': 'DOM-002', 'nodeId': self.alpha, 'formerKeyOf': [self.beta],
                    'message': f'DOM-002 is the key of {self.alpha}, which this read uses; it is also the former key '
                               f'(keyAliases) of {self.beta} (now DOM-003). Name that Node by its new key or its ID.'}
        for args in (('get', 'DOM-002'), ('references', 'DOM-002'), ('quality', '--node', 'DOM-002')):
            code, out, err = self.store_cli(*args)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(err), {'warning': expected}, args)
        self.assertEqual(json.loads(self.store_cli('get', 'DOM-002')[1])['id'], self.alpha)  # stdout unchanged
        for args in (('get', 'DOM-003'), ('get', self.alpha), ('references', 'DOM-001')):
            self.assertEqual(self.store_cli(*args)[2], '', args)

    def test_a_former_key_reads_its_holder_once_no_live_node_has_it(self):
        self.propose('prop_trash_alpha', {'opId': 'op_delete', 'action': 'delete_node', 'nodeId': self.alpha,
                                          'expectedRevision': self.read(self.alpha)['revision']})
        self.assertEqual(self.get('DOM-002')[1]['id'], self.beta)
        self.assertEqual(self.store_cli('get', 'DOM-002')[2], '')  # no live Node holds the key: no warning
        self.assertIn('DOM-002', reserved_node_keys(self.project))

    def test_the_report_shows_the_former_key_beside_the_new_one(self):
        code, out, _ = self.store_cli('report', 'design-status')
        self.assertEqual(code, 0)
        self.assertIn('`DOM-003 (DOM-002)`', out)

    def test_an_erased_kept_node_leaves_its_key_reserved_through_the_alias(self):
        self.apply(prepare_erasure(self.project, self.alpha))
        self.assert_valid()
        self.assertIn('DOM-002', reserved_node_keys(self.project))
        self.assertEqual(self.get('DOM-002')[1]['id'], self.beta)
        change, _ = compile_proposal(self.proposal(GAMMA, self.create_op('Rule C')), self.project)
        (create,) = [op for op in change['operations'] if op['action'] == 'create']
        self.assertEqual(create['data']['key'], 'DOM-004')
        create['data']['key'] = 'DOM-002'
        with self.assertRaises(ApplyError) as caught:
            prepare_apply(self.project, change)
        self.assertEqual(caught.exception.code, 'KEY_CONFLICT')


class AmbiguousAliasTests(MergeCase):
    def test_a_former_key_of_two_nodes_names_both_and_resolves_to_neither(self):
        alpha = self.branch('a', ALPHA, 'Rule A', EARLY)
        beta = self.branch('b', BETA, 'Rule B', LATE)
        gamma = self.branch('c', GAMMA, 'Rule C', LATER)
        self.merge('a', 'b', 'c')
        self.rekey()
        self.propose('prop_trash_alpha', {'opId': 'op_delete', 'action': 'delete_node', 'nodeId': alpha,
                                          'expectedRevision': self.read(alpha)['revision']})
        code, _, err = self.store_cli('get', 'DOM-002')
        self.assertEqual(code, 2)
        message = json.loads(err)['error']['message']
        self.assertIn('it is a former key (keyAliases) of', message)
        self.assertIn(beta, message)
        self.assertIn(gamma, message)


class RefusalTests(MergeCase):
    def setUp(self):
        super().setUp()
        self.alpha, self.beta = self.merged()

    def expect(self, code, function, *args, **kwargs):
        before = self.snapshot()
        with self.assertRaises((ApplyError, CompileError)) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.snapshot(), before)
        return str(caught.exception)

    def test_the_kept_holder_is_not_rekeyed(self):
        with self.assertRaises(RepairTargetError) as caught:
            prepare_restore(self.project, [self.path(self.alpha)])
        self.assertIn('not broken: it keeps key DOM-002 as the first-created holder', str(caught.exception))
        self.assertEqual(caught.exception.code, 'INVALID_INPUT')
        prepared = prepare_restore(self.project, [self.path(self.beta)])
        change = copy.deepcopy(prepared['changeSet'])
        change['operations'][0].update(path=self.path(self.alpha), targetId=self.alpha,
                                       beforeFileHash=self.file_hash(self.alpha))
        self.assertIn('not broken', self.expect('INVALID_OPERATION', prepare_apply, self.project, change))

    def tampered(self, change_data):
        change = copy.deepcopy(prepare_restore(self.project, all_records=True)['changeSet'])
        change_data(change['operations'][0]['data'])
        return change

    def test_a_rekey_changes_nothing_but_the_key(self):
        message = self.expect('INVALID_OPERATION', prepare_apply, self.project,
                              self.tampered(lambda d: d.update(title='Rule B, renamed')))
        self.assertIn('a rekey changes only the key of the journaled version', message)
        self.expect('INVALID_ENTITY', prepare_apply, self.project, self.tampered(lambda d: d.update(keyAliases=['DOM-009'])))
        self.expect('INVALID_ENTITY', prepare_apply, self.project, self.tampered(lambda d: d.pop('keyAliases')))
        self.expect('INVALID_ENTITY', prepare_apply, self.project, self.tampered(lambda d: d.update(key='ARC-009')))
        self.expect('INVALID_ENTITY', prepare_apply, self.project, self.tampered(lambda d: d.update(key='DOM-002')))
        message = self.expect('KEY_CONFLICT', prepare_apply, self.project, self.tampered(lambda d: d.update(key='DOM-001')))
        self.assertIn('Prepare the rekey again', message)

    def test_a_rekey_is_approved_by_a_human_at_a_terminal_only(self):
        prepared = prepare_restore(self.project, all_records=True)
        source = self.app.parent / 'repair.prepared.json'
        source.write_text(json.dumps(prepared), encoding='utf-8')
        code, out, err = self.run_cli('approve', source, '--by', 'agent', '--non-interactive')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(err)['error']['code'], 'NON_INTERACTIVE_APPROVAL')
        with self.assertRaises(ApplyError):
            apply_changeset(self.project, prepared, dict(self.approval(prepared), approvedVia='non_interactive'))
        self.assertEqual(self.read(self.beta)['key'], 'DOM-002')

    def test_a_rekey_or_a_rewrite_of_the_kept_holder_is_refused(self):
        kept = {'opId': 'op_rekey', 'action': 'rekey_node', 'path': self.path(self.alpha),
                'baseFileHash': self.file_hash(self.alpha)}
        rewrite = {'opId': 'op_rewrite', 'action': 'replace_node', 'path': self.path(self.alpha),
                   'baseFileHash': self.file_hash(self.alpha),
                   'node': {'layer': 'L1', 'type': 'glossary', 'title': 'Rule A', 'content': {'description': 'x'}}}
        before = self.snapshot()
        for operation in (kept, rewrite):
            result = check_proposal(self.proposal('prop_bad_' + operation['opId'][3:], operation), self.project)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('not broken: it keeps key DOM-002', ' '.join(result['errors']))
            with self.assertRaises(CompileError):
                compile_proposal(self.proposal('prop_bad_' + operation['opId'][3:], operation), self.project)
        self.assertEqual(self.snapshot(), before)

    def test_a_rewrite_of_a_later_holder_gets_a_new_key(self):
        rewrite = {'opId': 'op_rewrite', 'action': 'replace_node', 'path': self.path(self.beta),
                   'baseFileHash': self.file_hash(self.beta),
                   'node': {'layer': 'L1', 'type': 'glossary', 'title': 'Rule B, rewritten',
                            'content': {'description': 'About Rule B'}}}
        self.assertEqual(check_proposal(self.proposal('prop_rewrite', rewrite), self.project)['status'], 'passed')
        change, _ = compile_proposal(self.proposal('prop_rewrite', rewrite), self.project)
        (op,) = change['operations']
        self.assertEqual((op['source'], op['data']['key'], op['data']['keyAliases']), ('proposal', 'DOM-003', ['DOM-002']))
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['repairs'][0]['rekey'], {'from': 'DOM-002', 'to': 'DOM-003',
                                                           'keptPaths': [self.path(self.alpha)]})
        self.assertIn('    REKEY DOM-002 -> DOM-003 (DOM-002 stays a keyAlias; kept on '
                      f'{self.path(self.alpha)})', cli.describe_request(prepared))
        # A hand-built rewrite must still take a new, free key and keep the old one as its last keyAlias.
        for data, code in (({'key': 'DOM-002', 'keyAliases': ['DOM-002']}, 'INVALID_ENTITY'),
                           ({'keyAliases': ['DOM-009']}, 'INVALID_ENTITY'), ({'key': 'DOM-001'}, 'KEY_CONFLICT')):
            tampered = copy.deepcopy(change)
            tampered['operations'][0]['data'].update(data)
            self.expect(code, prepare_apply, self.project, tampered)
        self.apply(prepared)
        self.assert_valid()
        after = self.read(self.beta)
        self.assertEqual((after['key'], after['keyAliases'], after['title']), ('DOM-003', ['DOM-002'], 'Rule B, rewritten'))

    def test_a_rekey_is_not_rolled_back_and_erasing_the_kept_node_still_works(self):
        result = self.apply(prepare_restore(self.project, all_records=True))
        self.expect('UNSUPPORTED_OPERATION', prepare_rollback, self.project, result['changeSetId'], 'undo')
        self.apply(prepare_erasure(self.project, self.alpha))
        self.assert_valid()
        self.assertEqual(self.read(self.beta)['key'], 'DOM-003')

    def test_a_key_listed_among_its_own_former_keys_is_a_broken_record_the_journal_repairs(self):
        self.rekey()
        path = self.project / self.path(self.beta)
        document = self.read(self.beta)
        document['keyAliases'] = ['DOM-002', 'DOM-003']
        path.write_text(json.dumps(document, indent=2), encoding='utf-8')
        self.assertEqual(validate_project(self.project, quiet=True)[0],
                         [f'{self.path(self.beta)}: keyAliases: keyAliases holds its own key DOM-003'])
        report = check_repairs(self.project)
        (record,) = report['records']
        self.assertEqual((record['path'], record['state'], record['cause']), (self.path(self.beta), 'edited', 'schema'))
        self.assertEqual(record['errors'], [{'pointer': '/keyAliases', 'message': 'keyAliases holds its own key DOM-003'}])
        self.assertTrue(record['routes']['journal']['available'])
        self.assertEqual(plain_names(report['commands'][0]), 'inspan repair --all --out repair.prepared.json')
        self.rekey()
        self.assert_valid()
        self.assertEqual((self.read(self.beta)['key'], self.read(self.beta)['keyAliases']), ('DOM-003', ['DOM-002']))

    def test_a_trashed_nodes_key_a_merge_gave_a_live_node_names_the_holder_when_restore_is_refused(self):
        self.rekey()
        self.commit('rekey')
        self.git('checkout', '-b', 'c')
        gamma = self.create(GAMMA, 'Rule C', LATER)  # DOM-004 on branch c
        self.propose('prop_trash_gamma', {'opId': 'op_delete', 'action': 'delete_node', 'nodeId': gamma,
                                          'expectedRevision': 1})
        self.commit('trash gamma')
        self.git('checkout', 'main')
        self.git('checkout', '-b', 'd')
        delta = self.create('prop_rule_delta', 'Rule D', LATER)  # DOM-004 on branch d as well
        self.commit('delta')
        self.git('checkout', 'main')
        self.merge('c', 'd')
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        (entry,) = [e for e in json.loads(self.store_cli('trash')[1])]
        self.assertIn(f'{entry["id"]}: live/trash key collision: DOM-004 is held by a live Node;'
                      ' restore and deletion rollback are blocked until that Node is deleted', warnings)
        code, _, err = self.store_cli('restore', entry['id'], '--out', self.app.parent / 'restore.json')
        self.assertEqual(code, 2)
        message = json.loads(err)['error']['message']
        self.assertIn(f'key DOM-004 of {entry["id"]} is held by live Node {delta}', message)
        self.assertIn(f'inspan trash {entry["id"]}', message)
        self.assertIn('create_node', message)

    def test_reading_commands_leave_the_merged_store_unchanged(self):
        before = self.snapshot()
        for args in (('validate',), ('validate', '--fail-on', 'warning'), ('repair', '--check'),
                     ('get', 'DOM-002'), ('search', 'DOM-002'), ('guard', 'ci'), ('hook', 'git-post-merge')):
            self.store_cli(*args)
        self.assertEqual(self.snapshot(), before)


class MergeGuardTests(MergeCase):
    CI_NEXT = f'For CI: mkdir -p .github/workflows && inspan guard ci --project . > {CI_PATH}'

    def setUp(self):
        super().setUp()
        # Core's Git reads use the user's Git config: keep the developer's out.
        isolated = patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'})
        isolated.start()
        self.addCleanup(isolated.stop)

    def hook_path(self, event='post-merge'):
        return self.repo / '.git' / 'hooks' / event

    def install(self):
        code, out, _ = self.store_cli('guard', 'install')
        return code, json.loads(out)

    def test_guard_install_adds_both_hooks_once_and_never_overwrites_one(self):
        before = self.snapshot()
        code, result = self.install()
        self.assertEqual(code, 0)
        post_commit = 'git rev-parse -q --verify HEAD^2 >/dev/null 2>&1 && { inspan hook git-post-merge --project . || true; }'
        self.assertEqual(result, {
            'kind': 'merge_guard', 'status': 'installed', 'changed': True,
            'hooks': [{'event': 'post-merge', 'path': str(self.hook_path()),
                       'command': 'inspan hook git-post-merge --project . || true', 'status': 'installed', 'changed': True},
                      {'event': 'post-commit', 'path': str(self.hook_path('post-commit')), 'command': post_commit,
                       'status': 'installed', 'changed': True}],
            'ci': {'path': CI_PATH, 'command': 'inspan guard ci --project .'}, 'warnings': [],
            'next': ['After each merge, and after the commit that concludes a merge that stopped on conflicts, Git runs '
                     'inspan hook git-post-merge --project .; it prints the repair commands when Node keys or Artifact paths clash. A '
                     'rebase or cherry-pick runs neither hook: run inspan validate after one.', self.CI_NEXT]})
        self.assertEqual(hook_command('.', 'post-commit'), post_commit)
        for event in ('post-merge', 'post-commit'):
            self.assertEqual(self.hook_path(event).read_bytes(), hook_script('.', event))
            if os.name != 'nt':
                self.assertEqual(self.hook_path(event).stat().st_mode & 0o777, 0o755)
        self.assertIn(b'git rev-parse -q --verify HEAD^2 >/dev/null 2>&1 || exit 0\n', hook_script('.', 'post-commit'))
        self.assertEqual(self.snapshot(), before)
        code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (0, 'installed', False))
        self.assertEqual([entry['changed'] for entry in result['hooks']], [False, False])

        self.hook_path().write_bytes(b'#!/bin/sh\necho mine\n')
        code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (2, 'conflict', False))
        self.assertEqual([entry['status'] for entry in result['hooks']], ['conflict', 'installed'])
        self.assertIn(hook_command('.'), result['instructions'])
        self.assertEqual(result['next'], [self.CI_NEXT])
        self.assertEqual(self.hook_path().read_bytes(), b'#!/bin/sh\necho mine\n')
        # The line added by hand, as the instructions say, counts as installed.
        self.hook_path().write_bytes(b'#!/bin/sh\necho mine\n' + hook_command('.').encode() + b'\n')
        code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (0, 'installed', False))

    def test_an_existing_hook_of_one_event_still_gets_the_other(self):
        hooks = self.repo / '.git' / 'hooks'
        hooks.mkdir(exist_ok=True)
        self.hook_path('post-commit').write_bytes(b'#!/bin/sh\necho mine\n')
        code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (2, 'conflict', True))
        self.assertEqual([(e['event'], e['status'], e['changed']) for e in result['hooks']],
                         [('post-merge', 'installed', True), ('post-commit', 'conflict', False)])
        self.assertIn(hook_command('.', 'post-commit'), result['instructions'])
        self.assertEqual(self.hook_path('post-commit').read_bytes(), b'#!/bin/sh\necho mine\n')

    @unittest.skipIf(os.name == 'nt', 'symbolic links need privileges on Windows')
    def test_a_symlink_or_a_directory_at_a_hook_path_is_a_conflict_and_left_alone(self):
        hooks = self.repo / '.git' / 'hooks'
        hooks.mkdir(exist_ok=True)
        target = self.app.parent / 'shared-hook'
        target.write_bytes(hook_script('.'))
        self.hook_path().symlink_to(target)  # even a link to this very script: Core never writes through a link
        self.hook_path('post-commit').mkdir()
        code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (2, 'conflict', False))
        self.assertEqual([entry['status'] for entry in result['hooks']], ['conflict', 'conflict'])
        self.assertTrue(self.hook_path().is_symlink())
        self.assertTrue(self.hook_path('post-commit').is_dir())
        self.assertEqual(target.read_bytes(), hook_script('.'))

    def test_a_global_hooks_path_writes_nothing_and_names_where_git_runs_hooks(self):
        elsewhere = self.app.parent / 'globalhooks'
        config = self.app.parent / 'global.gitconfig'
        config.write_text(f'[core]\n\thooksPath = {elsewhere.as_posix()}\n', encoding='utf-8')
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config)}):
            code, result = self.install()
        self.assertEqual((code, result['status'], result['changed']), (2, 'conflict', False))
        self.assertIn(f'Git runs this repository\'s hooks from {elsewhere}', result['instructions'])
        self.assertEqual(result['hooks'][0]['path'], str(elsewhere / 'post-merge'))
        self.assertIn('post-commit: ' + hook_command('.', 'post-commit'), result['instructions'])
        self.assertFalse(self.hook_path().exists())
        self.assertFalse(self.hook_path('post-commit').exists())
        self.assertFalse(elsewhere.exists())

    def test_guard_install_warns_when_the_cache_is_tracked(self):
        (self.app / '.gitignore').write_text('.inspan.lock\n', encoding='utf-8')
        code, result = self.install()
        self.assertEqual((code, result['status']), (0, 'installed'))
        (warning,) = result['warnings']
        self.assertTrue(warning.startswith(".inspan/cache/ is not ignored by the repository's .gitignore"), warning)
        self.commit('track the cache')
        code, result = self.install()
        (warning,) = result['warnings']
        self.assertTrue(warning.startswith('.inspan/cache/ is tracked'), warning)
        self.assertIn('git rm -r --cached .inspan/cache', warning)

    def fresh_install(self, *init_args):
        """guard install right after git init and init (cache/ still empty), in a repository of its own."""
        temp = tempfile.TemporaryDirectory(prefix='inspan-freshguard-')
        self.addCleanup(temp.cleanup)
        app = Path(temp.name).resolve()
        self.git('init', '--initial-branch=main', cwd=app)
        code, out, _ = self.run_cli('init', app, *init_args)
        self.assertEqual(code, 0, out)
        self.assertEqual(list((app / '.inspan' / 'cache').iterdir()), [])
        code, out, _ = self.run_cli('--project', app / '.inspan', 'guard', 'install')
        self.assertEqual(code, 0, out)
        return app, json.loads(out)

    def test_guard_install_warns_right_after_init_when_no_gitignore_ignores_the_empty_cache(self):
        app, result = self.fresh_install()
        self.assertFalse((app / '.gitignore').exists())
        (warning,) = result['warnings']
        self.assertTrue(warning.startswith(".inspan/cache/ is not ignored by the repository's .gitignore"), warning)
        self.assertNotIn('git rm', warning)

    def test_guard_install_after_a_lite_init_does_not_warn_about_the_cache(self):
        app, result = self.fresh_install('--preset', 'lite')
        self.assertIn('.inspan/cache/', (app / '.gitignore').read_text(encoding='utf-8').splitlines())
        self.assertEqual(result['warnings'], [])

    @unittest.skipIf(os.name == 'nt', 'Windows directory names cannot contain a colon')
    def test_an_app_folder_starting_with_a_colon_is_judged_by_its_ignore_rule(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-colonguard-')
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name).resolve()
        app = repo / ':x'
        app.mkdir()
        self.git('init', '--initial-branch=main', cwd=repo)
        code, out, _ = self.run_cli('init', app)
        self.assertEqual(code, 0, out)
        (repo / '.gitignore').write_text(':x/.inspan/cache/\n', encoding='utf-8')
        code, out, _ = self.run_cli('--project', app / '.inspan', 'guard', 'install')
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)['warnings'], [])

    @unittest.skipIf(os.name == 'nt', 'the guard hooks are POSIX sh scripts')
    def test_the_hook_script_without_inspan_on_path_only_says_so(self):
        install_guard(self.project)
        empty = self.app.parent / 'empty-bin'
        empty.mkdir()
        sh = shutil.which('sh')
        result = subprocess.run([sh, str(self.hook_path())], cwd=self.repo, capture_output=True, timeout=30,
                                env={'PATH': str(empty), 'LC_ALL': 'C'})
        self.assertEqual((result.returncode, result.stdout), (0, b''))
        self.assertIn(b'inspan merge guard: inspan is not on PATH; run inspan validate yourself', result.stderr)

    def test_guard_install_follows_a_local_hooks_path_and_a_nested_project(self):
        nested = self.app / 'service'
        nested.mkdir()
        self.run_cli('init', nested, '--mode', 'autonomous')
        self.git('config', 'core.hooksPath', '.githooks')
        result = install_guard(nested / '.inspan')
        self.assertEqual(result['status'], 'installed')
        self.assertEqual(result['hooks'][0]['path'], str(self.repo / '.githooks' / 'post-merge'))
        self.assertEqual(result['hooks'][0]['command'], 'inspan hook git-post-merge --project service || true')
        for event in ('post-merge', 'post-commit'):
            self.assertEqual((self.repo / '.githooks' / event).read_bytes(), hook_script('service', event))

    def test_guard_install_outside_git_names_the_problem_and_writes_nothing(self):
        with tempfile.TemporaryDirectory(prefix='inspan-noguard-') as temp:
            app = Path(temp).resolve()
            self.run_cli('init', app, '--mode', 'autonomous')
            code, _, err = self.run_cli('--project', app / '.inspan', 'guard', 'install')
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(err)['error']['code'], 'NOT_GIT_WORKTREE')
            self.assertFalse((app / '.git').exists())

    def test_guard_ci_prints_a_workflow_that_fails_on_errors(self):
        code, out, _ = self.store_cli('guard', 'ci')
        self.assertEqual(code, 0)
        self.assertEqual(out.rstrip('\n'), ci_snippet(self.project).rstrip('\n'))
        self.assertTrue(out.startswith(f'# {CI_PATH}: '))
        self.assertIn('      - run: inspan validate --project . --fail-on error\n', out)
        self.assertNotIn('open-items', out, 'a project that is not managed keeps the validate step alone')
        self.assertFalse((self.repo / CI_PATH).exists())

    def test_guard_ci_of_a_managed_project_also_gates_the_code_links(self):
        """Config implementation.managed (init --preset greenfield|lite): the workflow adds the merge gate
        (open-items --fail-on merge --no-ledger) after the validate step, and the printed command parses."""
        for preset in ('greenfield', 'lite'):
            with self.subTest(preset=preset):
                app, _ = self.fresh_install('--preset', preset)
                code, out, _ = self.run_cli('--project', app / '.inspan', 'guard', 'ci')
                self.assertEqual(code, 0)
                steps = [line.strip() for line in out.splitlines() if line.strip().startswith('- run: inspan ')]
                self.assertEqual(steps, ['- run: inspan validate --project . --fail-on error',
                                         '- run: inspan open-items --project . --fail-on merge --no-ledger'])
                self.assertTrue(out.endswith(' --fail-on merge --no-ledger\n'))
                # The gate as the workflow runs it (the application is the repository root): a new project owes nothing.
                words = steps[1].split()[3:]  # open-items --project . --fail-on merge --no-ledger
                code, gate, _ = self.run_cli(words[0], '--project', app, *words[3:], '--format', 'json')
                gate = json.loads(gate)['gate']
                self.assertEqual((code, gate['status'], gate['failOn']), (0, 'passed', fail_on_categories([MERGE_GATE])))

    def test_the_hook_is_silent_on_a_valid_store_and_names_the_repair_after_a_clash(self):
        code, out, err = self.run_cli('hook', 'git-post-merge', '--project', self.app)
        self.assertEqual((code, out, err), (0, '', ''))
        alpha, beta = self.merged()
        before = self.snapshot()
        code, out, _ = self.run_cli('hook', 'git-post-merge', '--project', self.app)
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(), before)
        lines = out.splitlines()
        self.assertEqual(lines[:2], ['inspan merge guard: the design store has 1 structural error(s) after this merge.',
                                     '  duplicate node key: DOM-002'])
        self.assertIn(f'  DOM-002: {self.path(beta)} (gets a new key), {self.path(alpha)} (keeps it: created first)',
                      lines)
        prepared, approval = repair_files([model_repair.record_key(self.records()[self.path(beta)])])
        prepared, approval = str(Path(prepared)), str(Path(approval))
        self.assertIn('  ' + shlex.join(['inspan', 'repair', '--all', '--out', prepared]), lines)
        self.assertIn('  ' + shlex.join(['inspan', 'apply', prepared, '--approve', '--approval', approval]), lines)
        self.assertFalse(any('inspan approve' in line for line in lines), 'one line asks the approver at the terminal')
        self.assertEqual(lines[-1], f'Run these commands in {self.app} (or add --project {shlex.quote(str(self.app))}).')

    def run_in_app(self, line, stdin=''):
        """One printed command line, run in the application folder as the hook says (a human at a terminal)."""
        before = os.getcwd()
        os.chdir(self.app)
        try:
            with patch.object(cli_apply, 'interactive', return_value=True), \
                    patch.object(cli_apply, 'git_user_name', return_value=None), patch('sys.stdin', io.StringIO(stdin)):
                return self.run_cli(*shlex.split(line)[1:])
        finally:
            os.chdir(before)

    def repair_as_printed(self):
        """Run the hook's repair and apply lines; return the prepared file they named."""
        lines = self.run_cli('hook', 'git-post-merge', '--project', self.app)[1].splitlines()
        repair, apply = (line.strip() for line in lines if line.startswith(('  inspan repair ', '  inspan apply ')))
        code, _, err = self.run_in_app(repair)
        self.assertEqual(code, 0, err)
        prepared = shlex.split(repair)[-1]
        hash8 = decode_json((self.app / prepared).read_bytes())['requestHash'][:8]
        code, out, err = self.run_in_app(apply, f'Ada\nyes {hash8}\n')
        self.assertEqual((code, json.loads(out)['status']), (0, 'applied'), err)
        self.assert_valid()
        return prepared

    def test_a_second_merge_repair_names_new_files_beside_the_first_ones(self):
        """The printed repair files lie in design/ (created when missing) and are named after the clash, so the
        repair of a later clash never meets the files the first one left (both are written by exclusive create)."""
        self.merged()
        self.assertFalse((self.app / 'design').exists())
        first = self.repair_as_printed()
        self.assertEqual(Path(first).parent, Path('design'), first)
        self.assertRegex(Path(first).name, r'^repair-[0-9a-f]{12}\.prepared\.json$')
        self.commit('rekey')
        self.branch('c', GAMMA, 'Rule C', LATER)
        self.branch('d', 'prop_rule_delta', 'Rule D', LATER)  # both take DOM-004
        self.merge('c', 'd')
        second = self.repair_as_printed()
        self.assertNotEqual(second, first)
        self.assertEqual(sorted(p.name for p in (self.app / 'design').iterdir()),
                         sorted(Path(name).name for name in (first, second, *(
                             n[:-len('.prepared.json')] + '.approval.json' for n in (first, second)))))

    def test_the_hook_never_fails_even_without_a_store(self):
        with tempfile.TemporaryDirectory(prefix='inspan-nostore-') as temp:
            code, out, _ = self.run_cli('hook', 'git-post-merge', '--project', temp)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('inspan merge guard: could not check the design store'))

    def hooked_git(self):
        """Run git with the installed hooks (no core.hooksPath override, unlike GitFixture.git) and `inspan` on PATH."""
        shims = self.app.parent / 'bin'
        shims.mkdir()
        shim = shims / 'inspan'
        # The hook runs `inspan` from PATH: the installed executable under test, or this checkout.
        command = (shlex.quote(os.environ['INSPAN_TEST_CLI']) if os.environ.get('INSPAN_TEST_CLI') else
                   shlex.join([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan']))
        shim.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding='utf-8')
        shim.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', LC_ALL='C',
                   PATH=str(shims) + os.pathsep + env.get('PATH', ''))
        env.pop('PYTHONPATH', None)

        def run(*args, code=0):
            result = subprocess.run(['git', '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', *args],
                                    cwd=self.repo, env=env, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, code, result.stderr)
            return result.stdout.decode('utf-8') + result.stderr.decode('utf-8')
        return run

    @unittest.skipIf(os.name == 'nt', 'the post-merge hook is a POSIX sh script')
    def test_a_real_merge_runs_the_installed_hook(self):
        install_guard(self.project)
        git = self.hooked_git()
        alpha = self.branch('a', ALPHA, 'Rule A', EARLY)
        beta = self.branch('b', BETA, 'Rule B', LATE)
        self.assertNotIn('inspan merge guard', git('merge', '--no-edit', 'a'))
        output = git('merge', '--no-edit', 'b')
        self.assertEqual(output.count('inspan merge guard: the design store has'), 1)  # post-merge only, once
        self.assertIn('inspan merge guard: the design store has 1 structural error(s) after this merge.', output)
        self.assertIn(f'DOM-002: {self.path(beta)} (gets a new key), {self.path(alpha)} (keeps it: created first)', output)
        self.assertIn('inspan repair --all --out design/repair-', output)
        self.rekey()
        self.assert_valid()

    @unittest.skipIf(os.name == 'nt', 'the post-commit hook is a POSIX sh script')
    def test_a_merge_that_stopped_on_a_conflict_is_checked_when_its_commit_concludes_it(self):
        # Git runs no post-merge hook for a merge that stops on conflicts, in app code as here or anywhere.
        install_guard(self.project)
        git = self.hooked_git()
        nodes = {}
        for name, proposal, at in (('a', ALPHA, EARLY), ('b', BETA, LATE)):
            self.git('checkout', 'main')
            self.git('checkout', '-b', name)
            nodes[name] = self.create(proposal, f'Rule {name.upper()}', at)
            (self.app / 'app.txt').write_text(f'branch {name}\n', encoding='utf-8')
            self.commit(name)
        self.git('checkout', 'main')
        output = git('merge', '--no-edit', 'a')
        self.assertNotIn('inspan merge guard', output)
        output = git('merge', '--no-edit', 'b', code=1)
        self.assertIn('Merge conflict in app.txt', output)
        self.assertNotIn('inspan merge guard', output)
        (self.app / 'app.txt').write_text('both\n', encoding='utf-8')
        git('add', 'app.txt')
        output = git('commit', '--no-edit')
        self.assertIn('inspan merge guard: the design store has 1 structural error(s) after this merge.', output)
        self.assertIn(f'{self.path(nodes["b"])} (gets a new key)', output)
        # An ordinary commit is not a merge: the post-commit hook stays silent.
        self.rekey()
        output = git('commit', '--all', '-m', 'repair the merge')
        self.assertNotIn('inspan merge guard', output)
        self.assert_valid()

    def test_init_and_adapter_install_install_no_guard(self):
        with tempfile.TemporaryDirectory(prefix='inspan-hint-') as temp:
            app = Path(temp).resolve()
            self.init_git(app)
            result = json.loads(self.run_cli('init', app, '--mode', 'autonomous')[1])
            self.assertNotIn('mergeGuard', result)
            code, out, _ = self.run_cli('adapter', 'install', 'codex', '--project', app / '.inspan')
            self.assertEqual(code, 0, out)
            self.assertNotIn('mergeGuard', json.loads(out))
            self.assertFalse((app / '.git' / 'hooks' / 'post-merge').exists())
            self.assertFalse((app / '.git' / 'hooks' / 'post-commit').exists())
        self.repo = self.app


class FailOnTests(MergeCase):
    def test_fail_on_warning_fails_a_store_with_warnings_and_error_does_not(self):
        # A Node over validation.maxNodeBytes is a validate warning. (Every new-project type is bound to a content
        # rule, so an unbound-content warning cannot serve here.)
        big = self.create_op('Long rule')
        big['node']['content']['description'] = 'A long rule. ' * 100
        self.propose('prop_long', big)
        config = decode_json((self.project / 'config.json').read_bytes())
        self.propose('prop_limit', {'opId': 'op_limit', 'action': 'update_config', 'expectedRevision': config['revision'],
                                    'basis': 'user_explicit', 'reason': 'Small Nodes',
                                    'changes': [{'op': 'add', 'path': '/validation/maxNodeBytes', 'value': 1024}]})
        before = self.snapshot()
        code, out, _ = self.store_cli('validate')
        result = json.loads(out)
        self.assertEqual((code, result['status']), (0, 'passed'))
        self.assertTrue(result['warnings'])
        self.assertEqual(self.store_cli('validate', '--fail-on', 'error')[0], 0)
        code, out, _ = self.store_cli('validate', '--fail-on', 'warning')
        self.assertEqual((code, json.loads(out)), (1, {**result, 'exitCode': 1}))  # the same report, its own status
        self.assertEqual(self.snapshot(), before)

    def test_fail_on_error_fails_a_merged_clash(self):
        self.merged()
        for level in ('error', 'warning'):
            code, out, _ = self.store_cli('validate', '--fail-on', level)
            self.assertEqual((code, json.loads(out)['errors']), (1, ['duplicate node key: DOM-002']))


class KeySchemeTests(MergeCase):
    def config(self):
        return decode_json((self.project / 'config.json').read_bytes())

    def hashed(self, node_id, size=4):
        return 'DOM-' + hashlib.sha256(node_id.encode('utf-8')).hexdigest().upper()[:size]

    def test_issue_key_hashes_the_node_id_and_extends_it_on_collision(self):
        node_id = new_id('n', ALPHA, 'op_create')
        taken = {'DOM-001'}
        self.assertEqual(issue_key('L1', node_id, taken, 'hashed'), self.hashed(node_id))
        self.assertIn(self.hashed(node_id), taken)
        self.assertEqual(issue_key('L1', node_id, taken, 'hashed'), self.hashed(node_id, 5))
        self.assertEqual(issue_key('L1', node_id, {'DOM-001', 'DOM-0042'}, 'sequential'), 'DOM-043')
        self.assertEqual(issue_key('L1', node_id, {'DOM-001'}), 'DOM-002')
        self.assertEqual((key_scheme({}), key_scheme({'keyScheme': 'hashed'}), key_scheme(None)),
                         ('sequential', 'hashed', 'sequential'))

    def test_the_default_is_sequential_and_config_effective_shows_it(self):
        self.assertNotIn('keyScheme', self.config())
        code, out, _ = self.store_cli('config', '--effective')
        self.assertEqual((code, json.loads(out)['effective']['keyScheme']), (0, 'sequential'))

    def test_switching_to_hashed_keys_only_new_nodes(self):
        revision = self.config()['revision']
        _, info = self.propose('prop_hashed_keys',
                               {'opId': 'op_scheme', 'action': 'update_config', 'expectedRevision': revision,
                                'changes': [{'op': 'add', 'path': '/keyScheme', 'value': 'hashed'}]},
                               self.create_op('Hashed rule'))
        node_id = info['temporaryIds']['tmp:rule']
        self.assertEqual(self.config()['keyScheme'], 'hashed')
        self.assertEqual(self.read(node_id)['key'], self.hashed(node_id))
        self.assertEqual(self.read(self.base)['key'], 'DOM-001')
        self.assertEqual(json.loads(self.store_cli('config', '--effective')[1])['effective']['keyScheme'], 'hashed')
        revision = self.config()['revision']
        _, info = self.propose('prop_sequential_keys',
                               {'opId': 'op_scheme', 'action': 'update_config', 'expectedRevision': revision,
                                'changes': [{'op': 'replace', 'path': '/keyScheme', 'value': 'sequential'}]},
                               self.create_op('Sequential rule'))
        later = self.read(info['temporaryIds']['tmp:rule'])['key']
        self.assertTrue(later.startswith('DOM-') and later[4:].isdigit(), later)
        self.assertEqual(self.read(node_id)['key'], self.hashed(node_id))
        self.assert_valid()

    def test_hashed_keys_from_two_branches_merge_without_a_clash(self):
        revision = self.config()['revision']
        self.propose('prop_hashed_keys', {'opId': 'op_scheme', 'action': 'update_config', 'expectedRevision': revision,
                                          'changes': [{'op': 'add', 'path': '/keyScheme', 'value': 'hashed'}]})
        self.commit('hashed keys')
        alpha, beta = self.merged()
        self.assertEqual((self.read(alpha)['key'], self.read(beta)['key']), (self.hashed(alpha), self.hashed(beta)))
        self.assert_valid()

    def test_init_key_scheme_writes_the_config_field_only_when_given(self):
        with tempfile.TemporaryDirectory(prefix='inspan-scheme-') as temp:
            code, out, _ = self.run_cli('init', temp, '--key-scheme', 'hashed')
            self.assertEqual(code, 0, out)
            config = decode_json((Path(temp) / '.inspan' / 'config.json').read_bytes())
            self.assertEqual(config['keyScheme'], 'hashed')
            self.assertEqual(validate_project(Path(temp) / '.inspan', quiet=True)[0], [])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                cli.main(['init', str(Path(temp) / 'other'), '--key-scheme', 'random'])
            self.assertEqual(caught.exception.code, 64)
            self.assertFalse((Path(temp) / 'other' / '.inspan').exists())


if __name__ == '__main__':
    unittest.main()
