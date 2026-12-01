"""The bulk ledger on a scanned application and across folders.

Batches select files by path glob and split by folder; briefs from a scan index carry inventory IDs and point at the
Scanner role; `scan:f_…`/`scan:sf_…` citations count as exact sources in bulk map/where; a ledger follows its sources
when the project moves (content hash, `--root`, rebase onto an index built elsewhere); status warns about changed
sources; rebase names the batched sections whose text changed and keeps old scan file IDs citable; validate-proposal,
ledger init and status warn about another folder's inventory or scan index.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest


from inspan.core.bulk_input import BulkInputError, build_index, classify_by_rules, list_sections, scan_folder, section_text, with_root
from inspan.intake.ledger import (bulk_where, citation_targets, index_match, ledger_init, ledger_status, link_batch, make_batch,
                             rebase_ledger, source_map, split_batches)
from inspan.core.model_store import encode_json
from inspan.core.project import init_project
from inspan.code.scanner import artifact_suggestion, inventory_index, scan_inventory
from inspan.intake.source_report import render_source_map
from test_bulk_where_decide import run


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def save(self, name, value):
        path = self.root / name
        path.write_bytes(encode_json(value))
        return path

    def json_of(self, *args):
        code, out, err = run(*args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def error_of(self, *args):
        code, out, err = run(*args)
        self.assertEqual((code, out), (2, ''), err)
        return json.loads(err)['error']


class ScanAppCase(Case):
    """A small application scanned with inspan scan; the bulk ledger counts its files."""

    def setUp(self):
        super().setUp()
        self.app = self.root / 'app'
        self.write('app/README.md', '# Shop\n\nSell things.\n\n## Install\nnpm i\n')
        self.write('app/src/cart/cart.ts', 'export function addItem() {}\n' + '// filler\n' * 40)
        self.write('app/src/cart/total.ts', 'export const total = 1\n' + '// filler\n' * 40)
        self.write('app/src/user/user.ts', 'export function login() {}\n' + '// filler\n' * 40)
        init_project(self.app)
        self.inventory = scan_inventory(self.app)
        self.index = inventory_index(self.inventory)
        self.ledger = ledger_init(self.index, self.app, no_skeleton=True)
        self.sections = {(s['path'], tuple(s['headingPath'])): s for s in self.index['sections']}
        self.fact = {(f['kind'], f.get('title') or f.get('name')): f['id'] for f in self.inventory['facts']}
        self.file = {f['path']: f['id'] for f in self.inventory['files']}


class ScanIndexTests(ScanAppCase):
    def test_scan_index_marks_its_origin_and_gives_sections_their_fact_ids(self):
        self.assertEqual(self.index['origin'], 'scan_inventory')
        shop = self.sections[('README.md', ('Shop',))]
        self.assertEqual(shop['factIds'], [self.fact[('heading', 'Shop')]])
        self.assertEqual(self.sections[('README.md', ('Shop', 'Install'))]['factIds'], [self.fact[('heading', 'Install')]])
        self.assertEqual(self.sections[('src/cart/cart.ts', ())]['factIds'], [self.fact[('unit', 'addItem')]])
        self.assertEqual(build_index(classify_by_rules(scan_folder(self.app / 'src'), ['**=design'], actor='u'))['origin'],
                         'input_catalog')

    def test_brief_lists_inventory_ids_labels_whole_files_and_points_at_the_scanner(self):
        _, brief = make_batch(self.ledger, self.index, paths=['src/cart/**'], batch_id='b_01')
        self.assertEqual([s['path'] for s in brief['sections']], ['src/cart/cart.ts', 'src/cart/total.ts'])
        first = brief['sections'][0]
        self.assertEqual((first['fileId'], first['factIds']), (self.file['src/cart/cart.ts'], [self.fact[('unit', 'addItem')]]))
        self.assertIn(f"<!-- section {first['id']} | src/cart/cart.ts | (whole file) -->", brief['text'])
        self.assertIn('inspan agent show scanner --brief', brief['notes'][-1])
        self.assertIn('inspan agent show scanner --toc', brief['notes'][-1])
        self.assertNotIn('agent show modeling', ' '.join(brief['notes']))
        # A Markdown preamble keeps its name; a bulk-input brief points at the Scanner role too,
        # which now holds the batch rules (they left the Modeling instructions).
        docs = self.root / 'docs'
        self.write('docs/a.md', 'intro\n\n# A\nbody\n')
        index = build_index(classify_by_rules(scan_folder(docs), ['**=design'], actor='u'))
        _, plain = make_batch(ledger_init(index, self.app), index, paths=['a.md'])
        self.assertIn('| a.md | (preamble) -->', plain['text'])
        self.assertNotIn('fileId', plain['sections'][0])
        self.assertIn('inspan agent show scanner --brief', plain['notes'][-1])
        self.assertNotIn('agent show modeling', ' '.join(plain['notes']))

    def test_path_globs_select_files_and_refuse_a_glob_that_matches_nothing(self):
        listed = list_sections(self.index, paths=['src/**'])
        self.assertEqual([s['path'] for s in listed['sections']], ['src/cart/cart.ts', 'src/cart/total.ts', 'src/user/user.ts'])
        with self.assertRaises(BulkInputError) as caught:
            make_batch(self.ledger, self.index, paths=['lib/**'])
        self.assertEqual(caught.exception.code, 'UNKNOWN_FILE')
        index, ledger = self.save('index.json', self.index), self.save('l1.json', self.ledger)
        listed = self.json_of('bulk', 'sections', index, '--path', 'src/user/**')
        self.assertEqual([s['path'] for s in listed['sections']], ['src/user/user.ts'])
        error = self.error_of('bulk', 'batch', ledger, '--index', index, '--path', 'src/**', '--max-chars', '500',
                              '--brief-out', self.root / 'b.json')
        self.assertEqual(error['code'], 'BATCH_TOO_LARGE')
        self.assertIn('inspan bulk split', error['message'])


class SplitTests(ScanAppCase):
    def test_split_follows_folders_and_each_group_selects_exactly_its_sections(self):
        whole = split_batches(self.ledger, self.index, paths=['**'], max_chars=200000)
        self.assertEqual(len(whole['groups']), 1)
        self.assertEqual(whole['groups'][0]['select'], ['--path', '**'])
        cart = len(make_batch(self.ledger, self.index, paths=['src/cart/**'])[1]['text'])
        result = split_batches(self.ledger, self.index, paths=['src/**'], max_chars=cart)
        self.assertEqual([(g['folder'], g['select'], g['fits']) for g in result['groups']],
                         [('src/cart/', ['--path', 'src/cart/**'], True), ('src/user/', ['--path', 'src/user/**'], True)])
        for group in result['groups']:  # each select names exactly the group, and its brief is the measured size
            args = group['select']
            globs = [args[i + 1] for i in range(0, len(args), 2) if args[i] == '--path']
            _, brief = make_batch(self.ledger, self.index, paths=globs, max_chars=group['chars'])
            self.assertEqual(([s['id'] for s in brief['sections']], brief['chars']), (group['sectionIds'], group['chars']))
        # One file over the limit is a group of its own that does not fit; batched sections are left out.
        tiny = split_batches(self.ledger, self.index, paths=['src/cart/**'], max_chars=200)
        self.assertEqual([(g['sections'], g['fits']) for g in tiny['groups']], [(1, False), (1, False)])
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/**'])
        rest = split_batches(ledger, self.index, paths=['src/**'])
        self.assertEqual((rest['skipped'], [g['select'] for g in rest['groups']]),
                         ({'batched': 2, 'decided': 0}, [['--path', 'src/user/**']]))

    def test_cli_split_is_read_only(self):
        index, ledger = self.save('index.json', self.index), self.save('l1.json', self.ledger)
        before = ledger.read_bytes()
        result = self.json_of('bulk', 'split', ledger, '--index', index, '--path', 'src/**', '--max-chars', '1000')
        self.assertEqual(result['kind'], 'batch_split')
        self.assertTrue(all(group['chars'] <= 1000 for group in result['groups']))
        self.assertEqual(ledger.read_bytes(), before)


class ScanCitationTests(ScanAppCase):
    """Operations that cite inventory IDs are exact sources in bulk map and where, like section IDs."""

    def rescan(self):
        self.inventory = scan_inventory(self.app)
        self.index = inventory_index(self.inventory)
        self.ledger = ledger_init(self.index, self.app, no_skeleton=True)
        self.sections = {(s['path'], tuple(s['headingPath'])): s for s in self.index['sections']}
        self.fact = {(f['kind'], f.get('title') or f.get('name')): f['id'] for f in self.inventory['facts']}
        self.file = {f['path']: f['id'] for f in self.inventory['files']}

    def reflect(self, extra=()):
        ledger, _ = make_batch(self.ledger, self.index, paths=['**'], batch_id='b_01', max_chars=200000)
        nodes = (('vision', 'Shop vision', [f"scan:{self.fact[('heading', 'Shop')]} README title"]),
                 ('cart', 'Cart rule', [f"scan:{self.fact[('unit', 'addItem')]} addItem"]),
                 ('user', 'Login rule', [f"scan:{self.file['src/user/user.ts']}"]),
                 ('loose', 'Loose idea', ['scan:inventory'])) + tuple(extra)
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_scan_cite', 'status': 'ready',
                    'summary': 'scan', 'questions': [], 'assumptions': ['loose is inferred'], 'operations': [
                        {'opId': f'op_{key}', 'action': 'create_node', 'tempId': f'tmp:{key}', 'basis': 'inferred',
                         'reason': 'scan', 'sourceRefs': refs,
                         'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title, 'x-inferred': [{'id': f'qi_{key}', 'status': 'open', 'blocking': False, 'guess': title, 'question': 'Does this interpretation match the source?'}]}}}
                        for key, title, refs in nodes]}
        ledger = link_batch(ledger, 'b_01', 'prop_scan_cite', proposal=proposal)
        path = self.save('proposal.json', proposal)
        plan, prepared, approval = self.root / 'plan.json', self.root / 'prepared.json', self.root / 'approval.json'
        self.json_of('--project', self.app, 'compile', path, '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        return ledger, {n['title']: n['id'] for n in self.json_of('--project', self.app, 'list')}

    def test_scan_fact_and_file_citations_are_exact_in_map_and_where(self):
        ledger, nodes = self.reflect()
        found = source_map(ledger, self.index)
        self.assertEqual(found['counts']['nodes'], {'exact': 3, 'approx': 1, 'total': 4})
        exact = {found['nodes'][nodes[title]]['key']: [item['sectionId'] for item in found['nodes'][nodes[title]]['exact']]
                 for title in ('Shop vision', 'Cart rule', 'Login rule')}
        self.assertEqual(sorted(exact.values()), sorted([[self.sections[('README.md', ('Shop',))]['id']],
                                                         [self.sections[('src/cart/cart.ts', ())]['id']],
                                                         [self.sections[('src/user/user.ts', ())]['id']]]))
        self.assertIsNotNone(found['nodes'][nodes['Loose idea']]['approx'])
        where = bulk_where(ledger, self.index, 'src/cart/cart.ts')
        self.assertEqual([(c['id'], c['match']) for c in where['sections'][0]['candidates']][0], (nodes['Cart rule'], 'sourceRef'))
        report = render_source_map(source_map(ledger, self.index, file='src/cart/cart.ts'), 'markdown', 'en')['content']
        self.assertIn('| (whole file) | reflected | b_01 |', report)

    def test_file_citations_still_resolve_after_the_file_changes_and_the_ledger_is_rebased(self):
        ledger, nodes = self.reflect()
        user = self.sections[('src/user/user.ts', ())]['id']
        old_id = self.file['src/user/user.ts']
        index = self.index
        for round_ in (1, 2):  # the old ID survives later rebases too
            with (self.app / 'src' / 'user' / 'user.ts').open('a', encoding='utf-8') as handle:
                handle.write(f'// edit {round_}\n')
            new_index = inventory_index(scan_inventory(self.app))
            new_id = next(f['fileId'] for f in new_index['files'] if f['path'] == 'src/user/user.ts')
            self.assertNotEqual(new_id, old_id)  # a scan file ID is a hash of the content
            ledger = rebase_ledger(ledger, index, new_index)['ledger']
            index = new_index
            self.assertEqual(ledger['previousFileIds'][old_id], 'src/user/user.ts')
            self.assertNotIn(new_id, ledger['previousFileIds'])
            found = source_map(ledger, index)
            self.assertEqual(found['counts']['nodes'], {'exact': 3, 'approx': 1, 'total': 4})
            self.assertEqual([item['sectionId'] for item in found['nodes'][nodes['Login rule']]['exact']], [user])
        where = bulk_where(ledger, index, 'src/user/user.ts')
        self.assertEqual(where['sections'][0]['candidates'][0]['match'], 'sourceRef')
        # Without the ledger's previousFileIds the old ID cites nothing.
        self.assertNotIn('scan:' + old_id, citation_targets(index))

    def test_a_heading_without_a_body_is_cited_through_its_subsections(self):
        self.write('app/GUIDE.md', '# Guide\n\n## Step\ndo it\n\n## Check\nlook\n')
        self.rescan()
        guide = self.sections[('GUIDE.md', ('Guide',))]
        self.assertEqual((guide['leaf'], guide['bytes']), (False, 0))
        self.assertEqual(guide['factIds'], [self.fact[('heading', 'Guide')]])
        parts = [self.sections[('GUIDE.md', ('Guide', name))]['id'] for name in ('Step', 'Check')]
        targets = citation_targets(self.index)
        self.assertEqual(targets['scan:' + self.fact[('heading', 'Guide')]], parts)
        self.assertEqual(targets[guide['id']], parts)
        ledger, nodes = self.reflect(extra=(('guide', 'Guide flow', [f"scan:{self.fact[('heading', 'Guide')]}"]),))
        found = source_map(ledger, self.index)
        self.assertEqual(found['counts']['nodes'], {'exact': 4, 'approx': 1, 'total': 5})
        self.assertEqual([item['sectionId'] for item in found['nodes'][nodes['Guide flow']]['exact']], parts)
        guide_file = next(f for f in found['files'] if f['path'] == 'GUIDE.md')
        self.assertEqual(guide_file['exactNodeIds'], [nodes['Guide flow']])


class PortabilityTests(Case):
    """A ledger keeps working when its sources move: same content, another root."""

    def setUp(self):
        super().setUp()
        self.app = self.root / 'app'
        self.app.mkdir()
        init_project(self.app)
        self.write('docs/a.md', '# A\n\n## One\nfirst\n\n## Two\nsecond\n')
        self.index = build_index(classify_by_rules(scan_folder(self.root / 'docs'), ['**=design'], actor='u'))
        self.ledger = ledger_init(self.index, self.app)
        self.one = next(s['id'] for s in self.index['sections'] if s['headingPath'][-1:] == ['One'])

    def test_a_moved_folder_is_read_with_root_and_a_copy_index_matches_by_content(self):
        shutil.move(str(self.root / 'docs'), str(self.root / 'moved'))
        with self.assertRaises(BulkInputError) as caught:
            section_text(self.index, self.one)
        self.assertEqual(caught.exception.code, 'FOLDER_MISSING')
        moved = with_root(self.index, self.root / 'moved')
        self.assertEqual(section_text(moved, self.one)['text'], '## One\nfirst\n')
        self.assertEqual(index_match(self.ledger, moved), 'content')
        status = ledger_status(self.ledger, moved, summary=True)
        self.assertEqual([w['code'] for w in status['warnings']], ['index_root_changed'])
        self.assertEqual(ledger_status(self.ledger, self.index, summary=True)['warnings'][0]['code'], 'index_root_missing')
        bare = {k: v for k, v in self.ledger.items() if k != 'indexContentHash'}  # every ledger carries it
        with self.assertRaises(BulkInputError) as caught:
            ledger_status(bare, moved, summary=True)
        self.assertEqual(caught.exception.code, 'INVALID_LEDGER')
        # An index rebuilt in the new place has another catalogHash but the same content.
        rebuilt = build_index(classify_by_rules(scan_folder(self.root / 'moved'), ['**=design'], actor='u'))
        self.assertNotEqual(rebuilt['catalogHash'], self.index['catalogHash'])
        self.assertEqual(index_match(self.ledger, rebuilt), 'content')
        make_batch(self.ledger, rebuilt, section_ids=[self.one])  # batch reads the sources from the new root
        rebased = rebase_ledger(self.ledger, self.index, rebuilt)
        self.assertEqual([w['code'] for w in rebased['warnings']], ['root_changed'])
        self.assertEqual(rebased['ledger']['root'], rebuilt['root'])
        self.assertEqual(index_match(rebased['ledger'], rebuilt), 'exact')
        # CLI: --root on batch, section and status.
        index, ledger = self.save('index.json', self.index), self.save('l1.json', self.ledger)
        shown = self.json_of('bulk', 'section', index, self.one, '--root', self.root / 'moved')
        self.assertEqual(shown['text'], '## One\nfirst\n')
        self.assertEqual(self.error_of('bulk', 'section', index, self.one)['code'], 'FOLDER_MISSING')
        status = self.json_of('bulk', 'status', ledger, '--index', index, '--root', self.root / 'moved', '--summary')
        self.assertEqual([w['code'] for w in status['warnings']], ['index_root_changed'])
        self.json_of('bulk', 'batch', ledger, '--index', index, '--root', self.root / 'moved', '--section', self.one,
                     '--brief-out', self.root / 'brief.json', '--out', self.root / 'l2.json')

    def test_index_mismatch_points_at_rebase_and_root(self):
        self.write('docs/a.md', '# A\n\n## One\nchanged\n\n## Two\nsecond\n')
        other = build_index(classify_by_rules(scan_folder(self.root / 'docs'), ['**=design'], actor='u'))
        with self.assertRaises(BulkInputError) as caught:
            ledger_status(self.ledger, other)
        self.assertEqual(caught.exception.code, 'INDEX_MISMATCH')
        self.assertIn('inspan bulk rebase', str(caught.exception))
        self.assertIn('--root', str(caught.exception))
        self.assertNotIn('bulk drift', str(caught.exception))

    def test_status_warns_when_indexed_sources_changed(self):
        self.assertEqual(ledger_status(self.ledger, self.index, summary=True)['warnings'], [])
        self.write('docs/a.md', '# A\n\n## One\nchanged\n\n## Two\nsecond\n')
        warning = ledger_status(self.ledger, self.index, summary=True)['warnings'][0]
        self.assertEqual((warning['code'], warning['changedFiles'], warning['paths']), ('sources_changed', 1, ['a.md']))
        self.assertIn('bulk drift', warning['message'])
        self.assertEqual(ledger_status(self.ledger, self.index, summary=True, check_sources=False)['warnings'], [])
        with self.assertRaises(BulkInputError) as caught:
            section_text(self.index, self.one)
        self.assertEqual(caught.exception.code, 'SOURCE_CHANGED')
        self.assertIn('bulk scan → classify --rules-from → index', str(caught.exception))
        self.assertIn('bulk rebase', str(caught.exception))


class ScanPortabilityTests(ScanAppCase):
    def test_scan_index_of_a_moved_folder_and_scan_hints(self):
        shutil.move(str(self.app), str(self.root / 'moved'))
        with self.assertRaises(BulkInputError) as caught:
            inventory_index(self.inventory)
        self.assertEqual(caught.exception.code, 'FOLDER_MISSING')
        moved = with_root(self.index, self.root / 'moved')
        (self.root / 'moved' / 'src' / 'user' / 'user.ts').write_text('export function logout() {}\n', encoding='utf-8')
        user = self.sections[('src/user/user.ts', ())]['id']
        with self.assertRaises(BulkInputError) as caught:
            section_text(moved, user)
        self.assertIn('inspan scan inventory → inspan scan index', str(caught.exception))

    def test_validate_proposal_warns_about_an_inventory_of_another_folder(self):
        other = self.root / 'other'
        (other / 'src').mkdir(parents=True)
        (other / 'src' / 'huge.ts').write_text('export const huge = 1\n', encoding='utf-8')
        proposal = self.save('p.json', {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_root',
                                        'status': 'ready', 'summary': 's', 'questions': [], 'operations': [
                                            {'opId': 'op_art', 'action': 'create_artifact', 'basis': 'source_explicit', 'reason': 'r',
                                             'tempId': 'tmp:art', 'artifact': {'path': 'src/huge.ts', 'bindings': []}}]})
        foreign = self.save('inv-other.json', scan_inventory(other))
        own = self.save('inv-own.json', self.inventory)
        report = self.json_of('--project', self.app, 'validate-proposal', proposal, '--inventory', foreign)
        self.assertEqual(report['status'], 'passed')
        self.assertTrue(any('not in the project folder' in warning for warning in report['warnings']))
        code, out, _ = run('--project', self.app, 'validate-proposal', proposal, '--inventory', own)
        report = json.loads(out)
        self.assertEqual((code, report['status']), (1, 'failed'))
        self.assertFalse(any('not in the project folder' in warning for warning in report['warnings']))


class ProjectRootTests(ScanAppCase):
    def test_ledger_init_and_status_warn_about_a_scan_index_of_another_folder(self):
        self.assertEqual(ledger_status(self.ledger, self.index, summary=True)['warnings'], [])
        other = self.root / 'other'
        (other / 'src').mkdir(parents=True)
        (other / 'src' / 'a.ts').write_text('export const a = 1\n', encoding='utf-8')
        foreign = inventory_index(scan_inventory(other))
        status = ledger_status(ledger_init(foreign, self.app, no_skeleton=True), foreign, summary=True)
        warning = status['warnings'][0]
        self.assertEqual((warning['code'], warning['indexRoot'], warning['projectRoot']),
                         ('project_root_differs', str(other), str(self.app)))
        index, own = self.save('foreign.json', foreign), self.save('own.json', self.index)
        code, out, err = run('bulk', 'ledger', 'init', index, '--no-skeleton', '--project', self.app, '--out', self.root / 'l.json')
        self.assertEqual(code, 0, err)  # written; the warning is not fatal
        self.assertEqual(json.loads(err.splitlines()[0])['warning']['code'], 'PROJECT_ROOT_DIFFERS')
        self.assertEqual(json.loads((self.root / 'l.json').read_text())['root'], str(other))
        code, out, err = run('bulk', 'ledger', 'init', own, '--no-skeleton', '--project', self.app / '.inspan', '--out', self.root / 'l2.json')
        self.assertEqual((code, err), (0, ''))

    def test_artifact_suggestion_cites_the_inventory_without_its_absolute_path(self):
        draft = artifact_suggestion(self.inventory)
        self.assertEqual(draft['sourceRefs'], ['scan:inventory'])
        self.assertNotIn(str(self.root), json.dumps(draft))
        copy = self.root / 'copy'
        shutil.copytree(self.app / 'src', copy / 'src')
        shutil.copy(self.app / 'README.md', copy / 'README.md')
        init_project(copy)
        other = scan_inventory(copy)
        self.assertNotEqual(other['root'], self.inventory['root'])
        self.assertEqual(artifact_suggestion(other), draft, 'the same files in another checkout give the same draft')
        self.assertNotEqual(artifact_suggestion(self.inventory, registered=['src/cart/cart.ts'])['proposalId'],
                            draft['proposalId'])


class RebaseChangedTests(ScanAppCase):
    def test_rebase_reports_batched_sections_whose_text_changed(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/**'], batch_id='b_01')
        (self.app / 'src' / 'cart' / 'cart.ts').write_text('export function addItem(n) {}\n', encoding='utf-8')
        new_index = inventory_index(scan_inventory(self.app))
        rebased = rebase_ledger(ledger, self.index, new_index)
        cart = self.sections[('src/cart/cart.ts', ())]['id']
        self.assertEqual(rebased['changedSectionIds'], [cart])
        self.assertEqual({k: rebased['changedSections'][0][k] for k in ('state', 'batchIds')}, {'state': 'batched', 'batchIds': ['b_01']})
        self.assertEqual([w['code'] for w in rebased['warnings']], ['sections_changed'])
        # The CLI repeats the warning on stderr, with --out too.
        index, new, l2 = self.save('index.json', self.index), self.save('index-2.json', new_index), self.save('l2.json', ledger)
        code, out, err = run('bulk', 'rebase', l2, '--index', index, '--new-index', new, '--out', self.root / 'l3.json')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['changedSectionIds'], [cart])
        self.assertEqual(json.loads(err.splitlines()[0])['warning']['code'], 'SECTIONS_CHANGED')


if __name__ == '__main__':
    unittest.main()
