"""Field-test fixes for scan and the bulk ledger: Git hiding the application, AI harness folders, file ID order,
section copies, batch replay, planned Edges/Artifacts, ledger forks and `bulk merge`."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from inspan.cli import main as cli
from inspan.code.scanner import inventory_status, scan_inventory
from inspan.core.bulk_input import BulkInputError, build_index, classify_by_rules, scan_folder, section_copies
from inspan.core.model_store import encode_json
from inspan.core.project import init_project
from inspan.intake.ledger import (decide_many, find_ledger, fork_warnings, inflight_batches, ledger_init, ledger_status,
                                  link_batch, make_batch, merge_ledgers, proposal_targets)
from inspan.intake.ledger_core import latest_decisions

GIT_ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, relative, content='x\n'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def git_init(self, folder):
        if shutil.which('git') is None:
            self.skipTest('git is not installed')
        subprocess.run(['git', 'init', '-q'], cwd=folder, check=True, env=GIT_ENV)


class ScanTests(Folder):
    def test_an_enclosing_repository_that_ignores_the_folder_is_named(self):
        self.write('.gitignore', 'app/\n')
        self.write('app/src/main.py', 'def run(): pass\n')
        self.write('app/README.md', '# App\n')
        self.git_init(self.root)
        inventory = scan_inventory(self.root / 'app')
        self.assertTrue(all(entry['role'] == 'ignored' for entry in inventory['files']))
        warning = next(line for line in inventory['warnings'] if line.startswith('Git ignores every one'))
        self.assertIn('the folder app/ inside the repository at', warning)
        self.assertIn('own repository', warning)

    def test_a_nested_repository_is_named_with_the_folder_to_scan(self):
        self.write('top.md', '# Top\n')
        self.write('wms/src/main.py', 'def run(): pass\n')
        self.git_init(self.root)
        self.git_init(self.root / 'wms')
        inventory = scan_inventory(self.root)
        nested = [line for line in inventory['warnings'] if line.startswith('wms/ is a separate Git repository')]
        self.assertEqual(len(nested), 1)
        self.assertIn(f'inspan scan inventory {self.root / "wms"}', nested[0])
        self.assertFalse(any(line.startswith('Git ignores every one') for line in inventory['warnings']))  # top.md counts

    def test_a_clean_repository_has_no_git_warning(self):
        self.write('src/main.py', 'def run(): pass\n')
        self.git_init(self.root)
        self.assertEqual(scan_inventory(self.root)['warnings'], [])

    def test_ignored_build_copies_never_take_the_source_file_id(self):
        source = 'class Order:\n    pass\n'
        self.write('backend/build/Order.py', source)
        self.write('backend/src/Order.py', source)
        self.write('.gitignore', 'build/\n')
        self.git_init(self.root)
        files = {entry['path']: entry for entry in scan_inventory(self.root)['files']}
        original, copy = files['backend/src/Order.py'], files['backend/build/Order.py']
        self.assertEqual(copy['role'], 'ignored')
        self.assertFalse(original['id'].endswith('.2'))
        self.assertEqual(copy['id'], original['id'] + '.2')
        shutil.rmtree(self.root / 'backend' / 'build')
        rescanned = {entry['path']: entry for entry in scan_inventory(self.root)['files']}
        self.assertEqual(rescanned['backend/src/Order.py']['id'], original['id'])

    def test_skipped_harness_folders_come_with_the_rules_that_open_them(self):
        self.write('src/main.py', 'def run(): pass\n')
        self.write('.claude/settings.json', '{"hooks": {}}\n')
        self.write('.claude/settings.local.json', '{"token": "x"}\n')
        self.write('.claude/skills/review/SKILL.md', '# Review\n')
        self.write('.codex/config.toml', 'model = "x"\n')
        self.write('.github/workflows/ci.yml', 'on: push\n')
        inventory = scan_inventory(self.root)
        lines = [line for line in inventory['warnings'] if line.startswith('hidden AI harness folder')]
        self.assertEqual(len(lines), 2)
        self.assertIn("--role '.claude/**=config'", lines[0])
        status = inventory_status(inventory)
        self.assertEqual([item['path'] for item in status['harness']], ['.claude', '.codex', '.github/workflows/'])
        self.assertEqual(status['harness'][-1]['reason'], 'config_not_indexed')
        opened = scan_inventory(self.root, rules=['.claude/**=config', '.claude/**/*.md=doc', '.claude/**/*.local.*=ignored'])
        roles = {entry['path']: entry['role'] for entry in opened['files']}
        self.assertEqual((roles['.claude/settings.json'], roles['.claude/skills/review/SKILL.md'],
                          roles['.claude/settings.local.json']), ('config', 'doc', 'ignored'))
        self.assertFalse(any(line.startswith('hidden AI harness folder .claude/') for line in opened['warnings']))

    def test_a_harness_file_gets_a_file_rule_in_status_and_warnings(self):
        self.write('src/main.py', 'def run(): pass\n')
        self.write('.clinerules', 'Always write tests.\n')
        inventory = scan_inventory(self.root)
        status = inventory_status(inventory)
        self.assertEqual(status['harness'], [{'path': '.clinerules', 'reason': 'hidden',
                                              'include': "--role '.clinerules=config'"}])
        self.assertTrue(any(line.startswith('hidden AI harness file .clinerules was skipped') and
                            "--role '.clinerules=config'" in line for line in inventory['warnings']))
        opened = scan_inventory(self.root, rules=['.clinerules=config'])
        self.assertIn('.clinerules', [entry['path'] for entry in opened['files']])
        self.assertEqual(inventory_status(opened)['harness'], [])


LONG = 'This rule applies to every order line that leaves the warehouse after the cut-off time.\n'


class LedgerCase(Folder):
    def setUp(self):
        super().setUp()
        self.app = self.root / 'app'
        self.app.mkdir()
        init_project(self.app)
        self.docs = self.root / 'docs'
        self.write('docs/a.md', f'# A\n\n## Shared\n{LONG}\n## Own\nonly a.\n')
        self.write('docs/b.md', f'# B\n\n## Copied\n{LONG}\n## Short\nonly a.\n')
        self.index = build_index(classify_by_rules(scan_folder(self.docs), ['**=design'], actor='u'))
        self.sections = {(s['path'], s['headingPath'][-1]): s['id'] for s in self.index['sections']}
        self.ledger = ledger_init(self.index, self.app)
        self.work = self.root / 'work'
        self.work.mkdir()
        self.save('index.json', self.index)
        self.save('ledger-1.json', self.ledger)

    def save(self, name, value):
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode_json(value))
        return path

    def sid(self, path, heading):
        return self.sections[(path, heading)]


class SectionTests(LedgerCase):
    def test_same_text_in_another_file_is_a_section_copy_but_a_short_one_is_not(self):
        copies = section_copies(self.index)
        self.assertEqual(copies.get(self.sid('b.md', 'Copied')), self.sid('a.md', 'Shared'))
        self.assertNotIn(self.sid('b.md', 'Short'), copies)  # 'only a.' is shorter than MIN_COPY_BYTES
        _, brief = make_batch(self.ledger, self.index, section_ids=[self.sid('b.md', 'Copied')])
        self.assertEqual(brief['sections'][0]['copyOf']['sectionId'], self.sid('a.md', 'Shared'))

    def test_empty_headings_follow_the_chosen_sections_not_the_way_they_were_chosen(self):
        by_path = make_batch(self.ledger, self.index, paths=['a.md'])[1]
        ids = [s['id'] for s in self.index['sections'] if s['path'] == 'a.md' and s['leaf']]
        by_section = make_batch(self.ledger, self.index, section_ids=ids)[1]
        self.assertEqual(by_section['emptyHeadings'], by_path['emptyHeadings'])
        self.assertEqual([item['headingPath'] for item in by_path['emptyHeadings']], [['A']])
        partial = make_batch(self.ledger, self.index, section_ids=ids[:1])[1]
        self.assertEqual(partial['emptyHeadings'], [])

    def test_sections_file_and_replay_from_another_ledger(self):
        ids = [self.sid('a.md', 'Shared'), self.sid('a.md', 'Own')]
        listing = self.work / 'ids.txt'
        listing.write_text(f'# chosen\n{ids[0]}\n{ids[1]}  # second\n', encoding='utf-8')
        code, out, err = run('bulk', 'batch', self.work / 'ledger-1.json', '--index', self.work / 'index.json',
                             '--sections-file', listing, '--id', 'b_area', '--brief-out', self.work / 'brief.md',
                             '--text-out', self.work / 'brief.txt', '--out', self.work / 'ledger-2.json')
        self.assertEqual(code, 0, err)
        self.assertIn('BRIEF_IS_JSON', err)
        self.assertTrue((self.work / 'brief.txt').read_text(encoding='utf-8').startswith('<!-- section '))
        self.assertIn('textOutput', json.loads(out))
        source = json.loads((self.work / 'ledger-2.json').read_text(encoding='utf-8'))
        code, _, err = run('bulk', 'batch', self.work / 'ledger-1.json', '--index', self.work / 'index.json',
                           '--from-ledger', self.work / 'ledger-2.json', '--from-batch', 'b_area',
                           '--brief-out', self.work / 'brief2.json', '--out', self.work / 'other' / 'ledger-2.json')
        self.assertEqual(code, 2)  # the folder does not exist yet
        (self.work / 'other').mkdir()
        code, _, err = run('bulk', 'batch', self.work / 'ledger-1.json', '--index', self.work / 'index.json',
                           '--from-ledger', self.work / 'ledger-2.json', '--from-batch', 'b_area',
                           '--brief-out', self.work / 'brief2.json', '--out', self.work / 'other' / 'ledger-2.json')
        self.assertEqual(code, 0, err)
        self.assertIn('LEDGER_NOT_NEWEST', err)  # ledger-1 already has a newer revision: this write forks
        replayed = json.loads((self.work / 'other' / 'ledger-2.json').read_text(encoding='utf-8'))
        self.assertEqual(replayed['batches'][0]['batchId'], 'b_area')
        self.assertEqual(replayed['batches'][0]['sectionIds'], source['batches'][0]['sectionIds'])

    def test_an_existing_ledger_output_names_the_next_file(self):
        (self.work / 'ledger-2.json').write_text('x', encoding='utf-8')
        code, _, err = run('bulk', 'batch', self.work / 'ledger-1.json', '--index', self.work / 'index.json',
                           '--section', self.sid('a.md', 'Own'), '--brief-out', self.work / 'brief.json',
                           '--out', self.work / 'ledger-2.json')
        self.assertEqual(code, 2)
        self.assertIn('never overwritten', err)
        self.assertIn('ledger-2.json', err)

    def test_max_chars_help_names_the_range(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(['bulk', 'split', '--help'])
        self.assertIn('1..200000', ' '.join(out.getvalue().split()))


def draft(proposal_id, operations):
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': 's', 'operations': operations, 'questions': []}


def node_op(op_id, temp, title, refs):
    return {'opId': op_id, 'action': 'create_node', 'tempId': temp, 'basis': 'source_explicit', 'reason': 'r',
            'sourceRefs': refs, 'node': {'layer': 'DOM', 'type': 'core.business-rule', 'title': title}}


class InflightTests(LedgerCase):
    def two_batches(self, first_ops, second_ops):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.sid('a.md', 'Shared')], batch_id='b_one')
        ledger, _ = make_batch(ledger, self.index, section_ids=[self.sid('b.md', 'Copied')], batch_id='b_two')
        ledger = link_batch(ledger, 'b_one', 'prop_one', proposal=draft('prop_one', first_ops))
        return link_batch(ledger, 'b_two', 'prop_two', proposal=draft('prop_two', second_ops))

    def test_planned_edges_and_artifacts_are_recorded_and_contested(self):
        ops = [{'opId': 'op_link', 'action': 'link_nodes', 'from': 'n_a_001', 'to': 'n_b_002', 'type': 'depends_on'},
               {'opId': 'op_edge', 'action': 'update_edge', 'edgeId': 'e_007', 'changes': []},
               {'opId': 'op_art', 'action': 'create_artifact', 'tempId': 'tmp:art', 'artifact': {'path': 'src/A.py'}},
               {'opId': 'op_move', 'action': 'update_artifact', 'artifactId': 'a_9',
                'changes': [{'op': 'replace', 'path': '/path', 'value': 'src/B.py'}]},
               {'opId': 'op_upd', 'action': 'update_node', 'nodeId': 'n_c_003', 'changes': []}]
        edges, artifacts = proposal_targets(draft('prop_x', ops))
        self.assertEqual([edge['action'] for edge in edges], ['link_nodes', 'update_edge'])
        self.assertEqual(artifacts[1], {'opId': 'op_move', 'action': 'update_artifact', 'artifactId': 'a_9', 'path': 'src/B.py'})
        ledger = self.two_batches(ops, [ops[0], ops[2], ops[4]])
        self.assertIn('plannedEdges', ledger['batches'][0])
        flight = inflight_batches(ledger, self.index, exclude='b_two')
        kinds = sorted((item['kind'], item.get('id') or item.get('path') or item['link']['type'])
                       for item in flight['mine']['contestedUpdates'])
        self.assertEqual(kinds, [('artifact', 'src/A.py'), ('edge', 'depends_on'), ('node', 'n_c_003')])
        self.assertTrue(all(item['owner'] == 'b_one' for item in flight['mine']['contestedUpdates']))
        unlinked = link_batch(ledger, 'b_two', None)
        self.assertNotIn('plannedEdges', unlinked['batches'][1])

    def test_planned_nodes_citing_the_same_text_are_shared_sources(self):
        ledger = self.two_batches([node_op('op_a', 'tmp:a', 'Cut-off rule', [self.sid('a.md', 'Shared')])],
                                  [node_op('op_b', 'tmp:b', 'Shipping deadline', [self.sid('b.md', 'Copied') + ' quote'])])
        self.assertEqual(ledger['batches'][1]['plannedNodes'][0]['sourceRefs'], [self.sid('b.md', 'Copied')])
        flight = inflight_batches(ledger, self.index, exclude='b_two')
        shared = flight['mine']['sharedSources']
        self.assertEqual((shared[0]['tempId'], shared[0]['others'][0]['batchId']), ('tmp:b', 'b_one'))
        self.assertTrue(any('sharedSources' in note for note in flight['notes']))


class ForkTests(LedgerCase):
    def branch(self, folder, section, batch_id):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[section], batch_id=batch_id)
        return ledger, self.save(f'{folder}/ledger-2.json', ledger)

    def test_parallel_branches_are_reported_and_merged(self):
        one, one_path = self.branch('b1', self.sid('a.md', 'Own'), 'b_one')
        two, two_path = self.branch('b2', self.sid('b.md', 'Short'), 'b_two')
        codes = [warning['code'] for warning in fork_warnings(one, one_path)]
        self.assertEqual(codes, ['ledger_forked'])
        head = fork_warnings(one, one_path)[0]['heads'][0]
        self.assertEqual((head['path'], head['batches']), (str(two_path), ['b_two']))
        self.assertEqual(fork_warnings(self.ledger, self.work / 'ledger-1.json')[0]['code'], 'ledger_not_newest')
        status = ledger_status(one, self.index, ledger_path=one_path)
        self.assertIn('ledger_forked', [warning['code'] for warning in status['warnings']])
        self.assertIn('warnings', inflight_batches(one, self.index, ledger_path=one_path))
        code, out, err = run('bulk', 'merge', one_path, two_path, '--out', self.work / 'ledger-3.json')
        self.assertEqual(code, 0, err)
        merged = json.loads((self.work / 'ledger-3.json').read_text(encoding='utf-8'))
        self.assertEqual([batch['batchId'] for batch in merged['batches']], ['b_one', 'b_two'])
        self.assertEqual(merged['revision'], 3)
        self.assertEqual(json.loads(out)['merged']['added'], ['b_two'])
        self.assertEqual(fork_warnings(merged, self.work / 'ledger-3.json'), [])
        self.assertEqual([warning['code'] for warning in fork_warnings(one, one_path)], ['ledger_not_newest'])

    def test_a_colliding_batch_id_refuses_unless_renamed(self):
        one, _ = self.branch('b1', self.sid('a.md', 'Own'), 'b_01')
        two, _ = self.branch('b2', self.sid('b.md', 'Short'), 'b_01')
        with self.assertRaises(BulkInputError) as caught:
            merge_ledgers(one, [two])
        self.assertEqual(caught.exception.code, 'BATCH_CONFLICT')
        merged, report = merge_ledgers(one, [two], rename_conflicts=True)
        self.assertEqual([batch['batchId'] for batch in merged['batches']], ['b_01', 'b_02'])
        self.assertEqual(list(report['renamed'].values()), ['b_02'])

    def test_a_link_made_on_the_other_branch_is_carried_over(self):
        base, _ = make_batch(self.ledger, self.index, section_ids=[self.sid('a.md', 'Own')], batch_id='b_one')
        linked = link_batch(base, 'b_one', 'prop_one', proposal=draft('prop_one', []))
        decided, _ = make_batch(base, self.index, section_ids=[self.sid('b.md', 'Short')], batch_id='b_two')
        merged, report = merge_ledgers(decided, [linked])
        self.assertEqual(report['updated'], ['b_one'])
        self.assertEqual(merged['batches'][0]['proposalId'], 'prop_one')

    def test_inflight_reads_another_head_and_ledger_latest_finds_the_merge(self):
        one, one_path = self.branch('b1', self.sid('a.md', 'Own'), 'b_one')
        _, two_path = self.branch('b2', self.sid('b.md', 'Short'), 'b_two')
        code, out, err = run('bulk', 'inflight', one_path, '--index', self.work / 'index.json', '--with-ledger', two_path)
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(sorted(item['batchId'] for item in result['batches']), ['b_one', 'b_two'])
        code, out, _ = run('bulk', 'inflight', one_path, '--index', self.work / 'index.json',
                           '--out', self.work / 'inflight.json')
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)['contentOmitted'])
        design = self.app / 'design'
        design.mkdir()
        for name, path in (('ledger-2a.json', one_path), ('ledger-2b.json', two_path), ('index.json', self.work / 'index.json')):
            shutil.copy(path, design / name)
        self.assertEqual(find_ledger(self.app)['status'], 'ambiguous')
        merged, _ = merge_ledgers(one, [json.loads(two_path.read_text(encoding='utf-8'))])
        (design / 'ledger-3.json').write_bytes(encode_json(merged))
        code, out, _ = run('bulk', 'ledger', 'latest', '--project', self.app)
        self.assertEqual(code, 0)
        self.assertEqual((json.loads(out)['status'], json.loads(out)['revision']), ('found', 3))


    def test_a_saved_out_summary_beside_the_ledger_is_not_read_as_a_ledger(self):
        code, out, err = run('bulk', 'batch', self.work / 'ledger-1.json', '--index', self.work / 'index.json',
                             '--section', self.sid('a.md', 'Own'), '--brief-out', self.work / 'brief-1.json',
                             '--out', self.work / 'ledger-2.json')
        self.assertEqual(code, 0, err)
        (self.work / 'batch-1.result.json').write_text(out, encoding='utf-8')
        self.assertEqual(json.loads(out)['kind'], 'ledger')  # the summary keeps kind, project and previousHash
        code, _, err = run('bulk', 'batch', self.work / 'ledger-2.json', '--index', self.work / 'index.json',
                           '--section', self.sid('b.md', 'Short'), '--brief-out', self.work / 'brief-2.json',
                           '--out', self.work / 'ledger-3.json')
        self.assertEqual(code, 0, err)
        self.assertNotIn('LEDGER_FORKED', err)

    def unlink_on_one_branch(self):
        base, _ = make_batch(self.ledger, self.index, section_ids=[self.sid('a.md', 'Own')], batch_id='b_01')
        base = link_batch(base, 'b_01', 'prop_one', proposal=draft('prop_one', []))
        unlinked = link_batch(base, 'b_01', None)
        other, _ = make_batch(base, self.index, section_ids=[self.sid('b.md', 'Short')], batch_id='b_02')
        return unlinked, other

    def test_an_unlink_on_one_branch_is_not_undone_by_the_other(self):
        unlinked, other = self.unlink_on_one_branch()
        self.assertEqual(unlinked['batches'][0]['retiredProposalIds'], ['prop_one'])
        for mine, theirs in ((unlinked, other), (other, unlinked)):
            with self.assertRaises(BulkInputError) as caught:
                merge_ledgers(mine, [theirs])
            self.assertEqual(caught.exception.code, 'BATCH_CONFLICT')
        merged, report = merge_ledgers(unlinked, [other], lenient=True)
        self.assertIsNone(merged['batches'][0]['proposalId'])
        self.assertEqual(([item['code'] for item in report['conflicts']], report['updated'], report['added']),
                         (['BATCH_CONFLICT'], [], ['b_02']))

    def decided(self, ledger, section, *states, actor='u'):
        for state in states:  # each branch its own actor: one clock second must not make two decisions look shared
            ledger = decide_many(ledger, self.index, [section], state, reason='r', actor=actor)
        return ledger

    def test_decisions_compare_the_latest_state_of_each_branch(self):
        section = self.sid('a.md', 'Own')
        one = self.decided(self.ledger, section, 'reference', 'excluded')
        two = self.decided(self.ledger, section, 'reference', actor='other')
        for mine, theirs in ((one, two), (two, one)):
            with self.assertRaises(BulkInputError) as caught:
                merge_ledgers(mine, [theirs])
            self.assertEqual(caught.exception.code, 'DECISION_CONFLICT')
        merged, report = merge_ledgers(one, [two], lenient=True)
        self.assertEqual(latest_decisions(merged)[section]['state'], 'excluded')
        self.assertEqual(report['conflicts'][0]['sectionId'], section)
        agree = self.decided(self.ledger, section, 'reference', 'excluded', actor='other')
        merged, report = merge_ledgers(one, [self.decided(self.ledger, section, 'deferred', 'excluded', actor='other')])
        self.assertEqual(latest_decisions(merged)[section]['state'], 'excluded')
        self.assertEqual(report['conflicts'], [])
        self.assertEqual(merge_ledgers(one, [agree])[0]['decisions'][-1]['state'], 'excluded')

    def test_a_section_decided_on_one_branch_and_batched_on_the_other_is_reported(self):
        section = self.sid('a.md', 'Own')
        batched, _ = make_batch(self.ledger, self.index, section_ids=[section], batch_id='b_01')
        excluded = self.decided(self.ledger, section, 'excluded')
        for mine, theirs in ((excluded, batched), (batched, excluded)):
            _, report = merge_ledgers(mine, [theirs])
            self.assertEqual(report['decidedAcrossBatches'], [{'sectionId': section, 'state': 'excluded', 'batchId': 'b_01'}])
        one_path, two_path = self.save('b1/ledger-2.json', excluded), self.save('b2/ledger-2.json', batched)
        code, _, err = run('bulk', 'merge', one_path, two_path, '--out', self.work / 'ledger-3.json')
        self.assertEqual(code, 0, err)
        self.assertIn('DECIDED_ACROSS_BATCHES', err)

    def test_inflight_with_ledger_reports_what_merge_would_refuse(self):
        section = self.sid('a.md', 'Own')
        one = self.decided(self.ledger, section, 'reference')
        two, _ = make_batch(self.decided(self.ledger, section, 'excluded', actor='other'), self.index,
                            section_ids=[self.sid('b.md', 'Short')], batch_id='b_two')
        one_path, two_path = self.save('b1/ledger-2.json', one), self.save('b2/ledger-3.json', two)
        code, out, err = run('bulk', 'inflight', one_path, '--index', self.work / 'index.json', '--with-ledger', two_path)
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual([item['batchId'] for item in result['batches']], ['b_two'])
        self.assertEqual([item['code'] for item in result['withLedgers']['conflicts']], ['DECISION_CONFLICT'])
        code, _, err = run('bulk', 'merge', one_path, two_path, '--out', self.work / 'ledger-4.json')
        self.assertEqual(code, 2)
        self.assertIn('DECISION_CONFLICT', err)

if __name__ == '__main__':
    unittest.main()
