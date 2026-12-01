"""open-items `questions` (the ledger's recorded questions), the ledger it reads (`resolve_ledger`), `fold_report`
(--details, --category, --owner), the gate's owner, `digest`, and validate's suggested-Edge info line."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import shlex
import shutil
import unittest
from unittest.mock import patch

import test_bulk_where_decide as where_case
from project_support import example_copy
from test_conflict_record import ConflictCase, entry, reading
from inspan.core.conflict_record import cited_questions
from inspan.core.model_store import document_hash
from inspan.cli.check import summarize_suggested
from inspan.gui.overview import folded_warnings
from inspan.intake.ledger_find import FIND_FOLDERS, find_ledger, ledgers_in, places_stamp, resolve_ledger
from inspan.intake.ledger_sources import (ledger_questions, open_questions, question_state, questions_from_map,
                                          source_map)
from inspan.gui import api as gui_api
from inspan.report import open_items as open_items_module
from inspan.report.open_items import (FOLD_AT, FOLD_ROWS, digest, fold_report, gate, item_key, open_items,
                                      open_items_text)


def code_item(number, state='unobserved'):
    return {'artifactId': f'a_{number:03d}', 'path': f'src/f{number:03d}.py', 'state': state, 'staleReasons': [],
            'next': f'inspan artifact-observation record a_{number:03d}', 'owner': 'ai'}


def report_of(categories):
    """A report as open_items_from shapes it, of hand-made categories (the rest checked and empty)."""
    full = {name: {'status': 'checked', 'items': []} for name in open_items_module.CATEGORIES}
    full['questions'] = {'status': 'off', 'items': []}  # no ledger
    full.update(categories)
    counts = {name: (None if value['status'] == 'not_checked' else len(value['items'])) for name, value in full.items()}
    owners = {who: sum(item['owner'] == who for value in full.values() for item in value['items'])
              for who in open_items_module.OWNERS}
    return {'kind': 'open_items', 'status': 'open', 'counts': {**counts, 'total': sum(n or 0 for n in counts.values())},
            'owners': owners, 'digest': digest(full), 'categories': full, 'scope': {'managed': False},
            'authority': 'report_only', 'note': ''}


class QuestionStateTests(unittest.TestCase):
    def test_the_state_follows_the_batch_and_whether_it_blocks(self):
        # The same table as overview.mjs questionState (overview-issues.test.mjs).
        table = {('reflected', True): 'stale', ('reflected', False): 'carried', ('withdrawn', True): 'withdrawn',
                 ('not_applied', True): 'open', ('unlinked', False): 'open', ('reverted', True): 'open',
                 ('status_failed', False): 'open'}
        self.assertEqual({key: question_state(*key) for key in table}, table)


class LedgerQuestionTests(unittest.TestCase):
    setUp = where_case.BulkWhereDecideTests.setUp
    save = where_case.BulkWhereDecideTests.save
    json_of = where_case.BulkWhereDecideTests.json_of
    reflect_access_batch = where_case.BulkWhereDecideTests.reflect_access_batch

    def questioned(self):
        """b_access applied (its copy: one blocking question left from before the answer, one that blocked nothing),
        b_archive linked to a Proposal that is not applied (one blocking, one not): ledger l5 beside its index."""
        self.reflect_access_batch()
        p = self.paths
        ledger = json.loads(p['l3'].read_text(encoding='utf-8'))
        ledger['batches'][0]['questions'] = [
            {'id': 'q_carry', 'text': '관리자 범위는 그대로 둡니까?', 'blocking': False},
            {'id': 'q_left', 'text': f"{self.access['id']} 권한 이름이 둘입니다", 'blocking': True}]
        self.save('l3', ledger)
        l4, l5 = self.root / 'l4.json', self.root / 'l5.json'
        self.json_of('bulk', 'batch', p['l3'], '--index', p['index'], '--group', self.archive['id'], '--id', 'b_archive',
                     '--brief-out', self.root / 'brief2.json', '--out', l4)
        asked = self.root / 'archive.proposal.json'
        asked.write_text(json.dumps({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_archive', 'status': 'needs_clarification',
            'summary': 'Archive', 'operations': [],
            'questions': [{'id': 'q_later', 'text': '나중에 정해도 됩니까?', 'blocking': False},
                          {'id': 'q_days', 'text': '며칠 보관합니까?', 'blocking': True}]}), encoding='utf-8')
        self.json_of('bulk', 'link', l4, 'b_archive', '--proposal-file', asked, '--out', l5)
        return l5

    def test_rows_are_ordered_stale_open_carried_and_match_the_source_map(self):
        l5 = self.questioned()
        ledger = json.loads(l5.read_text(encoding='utf-8'))
        rows = open_questions(ledger, self.index, project=self.app)
        self.assertEqual([(row['questionId'], row['state']) for row in rows],
                         [('q_left', 'stale'), ('q_days', 'open'), ('q_later', 'open'), ('q_carry', 'carried')])
        left = rows[0]
        self.assertEqual((left['batchId'], left['batchState'], left['blocking'], left['sectionIds']),
                         ('b_access', 'reflected', True, [self.access['id']]))
        self.assertEqual(left['paths'], [where_case.DESIGN])
        self.assertTrue(left['changeSetId'].startswith('chg_'))
        # The GUI makes the same rows from its cached source map; the map's question rows carry the state.
        mapped = source_map(ledger, self.index, project=self.app)
        mapped_rows = questions_from_map(mapped)
        self.assertTrue(all(row['batchNodeIds'] == [] for row in mapped_rows))
        self.assertTrue(any(row['batchNodeIds'] for row in rows))
        self.assertEqual([{k: v for k, v in row.items() if k != 'batchNodeIds'} for row in mapped_rows],
                         [{k: v for k, v in row.items() if k != 'batchNodeIds'} for row in rows])
        self.assertEqual({q['id']: q['state'] for q in mapped['questions']},
                         {'q_carry': 'carried', 'q_left': 'stale', 'q_later': 'open', 'q_days': 'open'})

    def test_open_items_lists_them_with_owner_next_and_counts(self):
        l5 = self.questioned()
        found = ledger_questions(self.app, ledger=l5, index=self.paths['index'])
        self.assertEqual((found['status'], found['revision']), ('given', 5))
        report = open_items(self.app / '.inspan', project_arg=str(self.app), questions=found)
        category = report['categories']['questions']
        self.assertEqual((category['status'], category['ledger'], category['revision']), ('checked', str(l5), 5))
        self.assertEqual(category['byState'], {'stale': 1, 'open': 2, 'carried': 1})
        self.assertEqual([item['owner'] for item in category['items']], ['ai', 'human', 'human', 'human'])
        self.assertEqual((report['counts']['questions'], report['scope']['openQuestions']), (4, 4))
        self.assertGreaterEqual(report['owners']['human'], 3)
        stale, days = category['items'][0], category['items'][1]
        self.assertEqual(stale['next'], shlex.join(['inspan', 'bulk', 'link', str(l5), 'b_access', '--proposal-file',
                                                   '<answered-proposal.json>', '--out', str(self.root / 'l5-r6.json'),
                                                   '--project', str(self.app)]))
        self.assertEqual(days['next'], shlex.join(['inspan', 'bulk', 'map', str(l5), '--index', str(self.paths['index']),
                                                   '--file', where_case.DESIGN, '--project', str(self.app)]))
        self.assertNotIn('approvalMode', days)  # asked of the person in every approval mode
        # The gate: `any` and `questions` fail on them; the AI's items alone count with --owner ai.
        self.assertEqual(gate(report, ['questions'])['status'], 'failed')
        self.assertIn('questions', gate(report, list(open_items_module.CATEGORIES))['failed'])
        self.assertEqual(gate(report, ['questions'], owner='ai')['failed'], ['questions'])
        only_human = {**report, 'categories': {**report['categories'], 'questions': {
            **category, 'items': [item for item in category['items'] if item['owner'] == 'human']}}}
        self.assertEqual(gate(only_human, ['questions'], owner='ai'),
                         {'failOn': ['questions'], 'failed': [], 'notChecked': [], 'owner': 'ai', 'status': 'passed'})
        text = open_items_text(report)
        self.assertIn(f'Questions the ledger still holds for the person: 4\n  ledger: {l5} (revision 5)', text)
        self.assertIn('  - b_access q_left [stale, blocking]', text)

    def test_the_cli_finds_the_ledger_in_the_design_folder_or_takes_the_one_named(self):
        l5 = self.questioned()
        run = where_case.run
        # Nothing where it is looked for: off, and `any` passes as it would without a ledger.
        here = os.getcwd()
        os.chdir(self.app)
        self.addCleanup(os.chdir, here)
        code, out, _ = run('--project', self.app, 'open-items', '--format', 'json', '--fail-on', 'questions')
        result = json.loads(out)
        self.assertEqual((code, result['categories']['questions']['status'], result['counts']['questions']), (0, 'off', 0))
        # Named: the index is found beside it by its hash.
        code, out, _ = run('--project', self.app, 'open-items', '--format', 'json', '--fail-on', 'questions',
                           '--ledger', l5)
        result = json.loads(out)
        self.assertEqual((code, result['categories']['questions']['index']), (1, str(self.paths['index'])))
        # In <app>/design: found by itself. A fork (two newest ledgers) is not chosen: not checked, a draft gate.
        design = self.app / 'design'
        design.mkdir()
        shutil.copy(l5, design / 'ledger-5.json')
        shutil.copy(self.paths['index'], design / 'index.json')
        code, out, _ = run('--project', self.app, 'open-items', '--format', 'json', '--fail-on', 'questions')
        self.assertEqual((code, json.loads(out)['categories']['questions']['status']), (1, 'checked'))
        fork = json.loads(l5.read_text(encoding='utf-8'))
        fork['batches'][1]['questions'] = []
        (design / 'ledger-5b.json').write_text(json.dumps(fork), encoding='utf-8')
        fork['batches'][1]['questions'] = [fork['batches'][0]['questions'][0]]
        (design / 'ledger-5c.json').write_text(json.dumps(fork), encoding='utf-8')
        code, out, _ = run('--project', self.app, 'open-items', '--format', 'json', '--fail-on', 'questions')
        result = json.loads(out)
        category = result['categories']['questions']
        self.assertEqual((code, category['status'], category['reason'], result['gate']['status']),
                         (0, 'not_checked', 'LEDGER_AMBIGUOUS', 'draft'))
        self.assertIn('pass --ledger <ledger> --index <index>', category['message'])
        # --no-ledger: off whatever is there.
        code, out, _ = run('--project', self.app, 'open-items', '--format', 'json', '--fail-on', 'any', '--no-ledger',
                           '--category', 'questions')
        result = json.loads(out)
        self.assertEqual((result['categories']['questions']['status'], list(result['categories'])), ('off', ['questions']))
        code, _, err = run('--project', self.app, 'open-items', '--index', self.paths['index'])
        self.assertEqual((code, json.loads(err)['error']['code']), (2, 'INVALID_INPUT'))

    def test_resolve_ledger_says_why_none_is_chosen(self):
        self.assertEqual(resolve_ledger(self.app, cwd=self.root / 'nowhere'), {'status': 'none'})
        alone = self.root / 'alone'
        alone.mkdir()
        shutil.copy(self.paths['l1'], alone / 'l1.json')
        found = resolve_ledger(self.app, alone / 'l1.json')
        self.assertEqual((found['status'], found['reason']), ('no_index', 'NO_INDEX'))
        broken = self.root / 'broken.json'
        broken.write_text('{', encoding='utf-8')
        self.assertEqual(resolve_ledger(self.app, broken)['reason'], 'LEDGER_UNREADABLE')
        unread = ledger_questions(self.app, ledger=broken, index=self.paths['index'])
        self.assertEqual((unread['status'], unread['reason']), ('unreadable', 'LEDGER_UNREADABLE'))
        category = open_items(self.app / '.inspan', questions=unread)['categories']['questions']
        self.assertEqual((category['status'], category['reason']), ('not_checked', 'LEDGER_UNREADABLE'))


    def forked(self):
        """work/a: l5; work/b: a fork of it (the same revision 5) whose b_archive also asks q_extra; work/c: another
        chain's revision 6 made from the fork that holds b_archive without q_days (linked again there); work/scan: the
        index. No index beside any ledger."""
        l5 = self.questioned()
        work = self.root / 'work'
        for name in ('a', 'b', 'c', 'scan'):
            (work / name).mkdir(parents=True)
        shutil.copy(l5, work / 'a' / 'ledger-5.json')
        shutil.copy(self.paths['index'], work / 'scan' / 'index.json')
        ledger = json.loads(l5.read_text(encoding='utf-8'))
        fork = json.loads(json.dumps(ledger))
        fork['batches'][1]['questions'].append({'id': 'q_extra', 'text': '하나 더 묻습니다', 'blocking': False})
        (work / 'b' / 'ledger-5b.json').write_text(json.dumps(fork), encoding='utf-8')
        newer = json.loads(json.dumps(fork))
        newer.update(revision=6, previousHash='0' * 64)
        newer['batches'][1]['questions'] = [q for q in newer['batches'][1]['questions'] if q['id'] != 'q_days']
        (work / 'c' / 'ledger-6.json').write_text(json.dumps(newer), encoding='utf-8')
        return work

    def test_several_ledgers_or_a_folder_merge_into_one_list(self):
        work = self.forked()
        a, b, c = work / 'a' / 'ledger-5.json', work / 'b' / 'ledger-5b.json', work / 'c' / 'ledger-6.json'
        index = str(work / 'scan' / 'index.json')
        self.assertEqual(ledgers_in(work), {'status': 'found', 'ledgers': [str(a), str(b), str(c)]})
        here = os.getcwd()
        os.chdir(self.app)
        self.addCleanup(os.chdir, here)
        code, out, err = where_case.run('--project', self.app, 'open-items', '--format', 'json', '--category',
                                        'questions', '--details', '--ledger', work)
        self.assertEqual(code, 0, err)
        category = json.loads(out)['categories']['questions']
        self.assertEqual(category['status'], 'checked')
        self.assertEqual([(entry['ledger'], entry['index'], entry['revision'], entry['questions'])
                          for entry in category['ledgers']],
                         [(str(a), index, 5, 4), (str(b), index, 5, 5), (str(c), index, 6, 4)])
        rows = {item['questionId']: item for item in category['items']}
        # One row for a question several chains carry, from the ledger of the highest revision; q_days is left out
        # because the newer ledger holds its batch without it.
        self.assertEqual([item['questionId'] for item in category['items']], ['q_left', 'q_later', 'q_extra', 'q_carry'])
        self.assertEqual((rows['q_left']['ledger'], rows['q_left']['ledgers']), (str(c), [str(a), str(b), str(c)]))
        self.assertEqual(rows['q_left']['next'], shlex.join(['inspan', 'bulk', 'link', str(c), 'b_access', '--proposal-file',
                                                           '<answered-proposal.json>', '--out',
                                                           str(work / 'c/ledger-6-r7.json'), '--project', str(self.app)]))
        self.assertEqual((rows['q_extra']['ledger'], rows['q_extra']['ledgers']), (str(c), [str(b), str(c)]))
        self.assertTrue(rows['q_extra']['next'].startswith(shlex.join(['inspan', 'bulk', 'map', str(c), '--index', index])))
        self.assertEqual(category['superseded'], [{'questionId': 'q_days', 'batchId': 'b_archive', 'ledger': str(c)}])
        self.assertEqual(category['unread'], [])
        # Named one by one: the same merge; the folded command repeats every --ledger.
        code, out, _ = where_case.run('--project', self.app, 'open-items', '--ledger', a, '--ledger', b)
        self.assertIn('ledgers: 2, their questions merged', out)
        self.assertIn('(in 2 ledgers)', out)
        self.assertIn(f'  - {b} (revision 5, 5 question(s))', out)
        code, out, _ = where_case.run('--project', self.app, 'open-items', '--format', 'json', '--ledger', a,
                                      '--ledger', b, '--ledger', self.root / 'nowhere')
        category = json.loads(out)['categories']['questions']
        self.assertEqual((category['status'], [entry['reason'] for entry in category['unread']]),
                         ('checked', ['LEDGER_UNREADABLE']))
        with patch.object(open_items_module, 'FOLD_AT', 2):
            code, out, _ = where_case.run('--project', self.app, 'open-items', '--format', 'json', '--ledger', a,
                                          '--ledger', b)
        self.assertEqual(json.loads(out)['categories']['questions']['folded']['details'],
                         shlex.join(['inspan', 'open-items', '--category', 'questions', '--details', '--ledger', str(a),
                                     '--ledger', str(b), '--project', str(self.app)]))

    def test_the_index_is_found_beside_the_ledger_folder_and_in_the_design_folder(self):
        work = self.forked()
        a = work / 'a' / 'ledger-5.json'
        found = resolve_ledger(self.app, a)
        self.assertEqual((found['status'], found['index'], found['revision']),
                         ('given', str(work / 'scan' / 'index.json'), 5))
        # The same files and sections read from another folder: found by the ledger's indexContentHash.
        moved = json.loads((work / 'scan' / 'index.json').read_text(encoding='utf-8'))
        moved['root'] = str(self.root / 'elsewhere')
        (work / 'scan' / 'index.json').write_text(json.dumps(moved), encoding='utf-8')
        self.assertEqual(resolve_ledger(self.app, a)['index'], str(work / 'scan' / 'index.json'))
        (work / 'scan' / 'index.json').unlink()
        self.assertEqual(resolve_ledger(self.app, a)['reason'], 'NO_INDEX')
        design = self.app / 'design' / 'index'
        design.mkdir(parents=True)
        shutil.copy(self.paths['index'], design / 'index.json')
        self.assertEqual(resolve_ledger(self.app, a)['index'], str(design / 'index.json'))

    def test_auto_find_takes_its_index_only_from_the_folders_places_stamp_covers(self):
        # The GUI follows a new ledger only when places_stamp changes: an index beside <app>/design (not stamped)
        # would let the stamp stay equal while the answer changes, so find_ledger leaves it to a ledger given.
        l5 = self.questioned()
        design, scan = self.app / 'design', self.app / 'scan'
        design.mkdir(exist_ok=True)
        scan.mkdir()
        shutil.copy(l5, design / 'ledger-5.json')
        shutil.copy(self.paths['index'], scan / 'index.json')
        nowhere = self.root / 'nowhere'
        stamp = places_stamp(self.app, nowhere)
        self.assertEqual(find_ledger(self.app, nowhere), {'status': 'no_index', 'ledger': str(design / 'ledger-5.json')})
        (scan / 'index.json').unlink()
        self.assertEqual(places_stamp(self.app, nowhere), stamp)
        shutil.copy(self.paths['index'], scan / 'index.json')
        self.assertEqual(resolve_ledger(self.app, design / 'ledger-5.json')['index'], str(scan / 'index.json'))
        # In a stamped folder, an index of the same sections read from another folder is found by its content hash.
        moved = json.loads(self.paths['index'].read_text(encoding='utf-8'))
        moved['root'] = str(self.root / 'elsewhere')
        (design / 'index.json').write_text(json.dumps(moved), encoding='utf-8')
        found = find_ledger(self.app, nowhere)
        self.assertEqual((found['status'], found['index']), ('found', str(design / 'index.json')))

    def test_ledgers_below_the_design_folder_are_found(self):
        l5 = self.questioned()
        deep = self.app / 'design' / 'bulk' / 'docs'
        deep.mkdir(parents=True)
        shutil.copy(l5, deep / 'ledger-5.json')
        (self.app / 'design' / 'scan').mkdir()
        shutil.copy(self.paths['index'], self.app / 'design' / 'scan' / 'index.json')
        found = find_ledger(self.app, self.root / 'nowhere')
        self.assertEqual((found['status'], found['ledger'], found['index']),
                         ('found', str(deep / 'ledger-5.json'), str(self.app / 'design' / 'scan' / 'index.json')))
        # A second chain below it: not chosen, and open-items says how to merge them.
        fork = json.loads(l5.read_text(encoding='utf-8'))
        fork['batches'][1]['questions'] = []
        (self.app / 'design' / 'bulk' / 'ledger-5b.json').write_text(json.dumps(fork), encoding='utf-8')
        found = resolve_ledger(self.app, cwd=self.root / 'nowhere')
        self.assertEqual(found['reason'], 'LEDGER_AMBIGUOUS')
        self.assertIn(shlex.join(['--ledger', str(self.app / 'design/bulk/docs/ledger-5.json'), '--ledger',
                                 str(self.app / 'design/bulk/ledger-5b.json')]), found['message'])
        # Bounded: more folders below <app>/design than are read chooses nothing.
        for number in range(FIND_FOLDERS):
            (self.app / 'design' / f'more-{number:02d}').mkdir()
        found = resolve_ledger(self.app, cwd=self.root / 'nowhere')
        self.assertEqual((found['status'], found['reason']), ('truncated', 'LEDGER_TRUNCATED'))
        self.assertIn('folders below it', found['message'])

    def test_the_gui_route_reads_the_server_ledger_and_folds_a_long_category(self):
        l5 = self.questioned()
        ctx = gui_api.GuiContext(self.app / '.inspan')
        self.assertEqual(gui_api.open_items_payload(ctx)['result']['categories']['questions'], {'status': 'off'})
        ctx.bulk = (l5, self.paths['index'])
        payload = gui_api.open_items_payload(ctx)
        result = payload['result']
        cli = open_items(self.app / '.inspan', project_arg=str(ctx.app),
                         questions=ledger_questions(self.app, ledger=l5, index=self.paths['index']))
        self.assertEqual(result['counts'], cli['counts'])
        self.assertEqual(result['digest'], cli['digest'], 'the same items as the CLI')
        human = result['work']['human']
        self.assertEqual([row['questionId'] for row in human['rows'] if row['category'] == 'questions'],
                         ['q_days', 'q_later', 'q_carry'])
        self.assertEqual(human['byCategory']['questions'], 3)
        self.assertTrue(human['rows'][0]['command'].startswith(shlex.join(['inspan', 'bulk', 'map', str(l5)])))
        self.assertEqual([row['questionId'] for row in result['work']['ai']['rows'] if row['category'] == 'questions'],
                         ['q_left'])
        # More than FOLD_AT of one category: one folded entry, its rows left to ?category=.
        with patch.object(open_items_module, 'FOLD_AT', 2):
            human = gui_api.open_items_payload(ctx)['result']['work']['human']
            self.assertEqual([row['category'] for row in human['rows']].count('questions'), 0)
            folded, = human['folded']
            self.assertEqual((folded['category'], folded['total'], folded['by']['state']),
                             ('questions', 3, {'open': 2, 'carried': 1}))
            self.assertEqual(folded['details'], ctx.cli('open-items', '--category', 'questions', '--details', '--owner',
                                                         'human', '--ledger', str(l5), '--index', str(self.paths['index'])))
            self.assertEqual(human['listed'], human['total'] - 3)
            page = gui_api.open_items_payload(ctx, 'human', None, 'questions')['result']['work']['human']
            self.assertEqual(([row['questionId'] for row in page['rows']], page['category'], page['folded']),
                             (['q_days', 'q_later', 'q_carry'], 'questions', []))
        with self.assertRaises(ValueError):
            gui_api.open_items_payload(ctx, None, None, 'questions')
        # A ledger the server cannot read: not checked.
        broken = self.root / 'broken.json'
        broken.write_text('{', encoding='utf-8')
        ctx.bulk = (broken, self.paths['index'])
        category = gui_api.open_items_payload(ctx)['result']['categories']['questions']
        self.assertEqual((category['status'], category['reason']), ('not_checked', 'LEDGER_UNREADABLE'))

class FoldTests(unittest.TestCase):
    def test_a_long_category_keeps_five_items_and_says_how_the_rest_count(self):
        items = [code_item(n) for n in range(13)] + [code_item(n, 'changed') for n in range(13, 15)]
        report = report_of({'code': {'status': 'checked', 'items': items}})
        folded = fold_report(report, project_arg='app')
        code = folded['categories']['code']
        self.assertEqual(len(code['items']), FOLD_ROWS)
        self.assertEqual(code['folded'], {'total': 15, 'shown': FOLD_ROWS, 'by': {'state': {'unobserved': 13, 'changed': 2}},
                                          'details': 'inspan open-items --category code --details --project app'})
        self.assertEqual((folded['counts'], folded['owners'], folded['digest']),
                         (report['counts'], report['owners'], report['digest']))
        text = open_items_text(fold_report(report, categories=['code'], project_arg='app'))
        self.assertEqual(text.count('  - src/'), FOLD_ROWS)
        self.assertIn('  … 10 more of 15 (unobserved 13, changed 2): inspan open-items --category code --details '
                      '--project app', text)
        self.assertEqual(len(fold_report(report, details=True)['categories']['code']['items']), 15)
        # Exactly FOLD_AT items do not fold.
        small = report_of({'code': {'status': 'checked', 'items': items[:FOLD_AT]}})
        self.assertNotIn('folded', fold_report(small)['categories']['code'])

    def test_category_and_owner_narrow_what_is_printed(self):
        human = {'edgeId': 'e_1', 'type': 'depends_on', 'from': 'n_a', 'to': 'n_b', 'fromKey': 'A', 'toKey': 'B',
                 'fromLayer': 'L2', 'toLayer': 'L3', 'next': 'inspan edge e_1', 'owner': 'human'}
        report = report_of({'code': {'status': 'checked', 'items': [code_item(1)]},
                            'edges': {'status': 'checked', 'items': [human]}})
        only = fold_report(report, categories=['edges'], owner='ai')
        self.assertEqual(list(only['categories']), ['edges'])
        self.assertEqual(only['categories']['edges']['items'], [])
        self.assertEqual(only['shown'], {'categories': ['edges'], 'owner': 'ai', 'details': False})
        self.assertIn('Suggested Edges (deciding them is optional): 0 for the AI (1 in all)', open_items_text(only))

    def test_edges_fold_by_type_and_layer_pair(self):
        edges = [{'edgeId': f'e_{n:02d}', 'type': 'depends_on' if n % 3 else 'implements', 'from': 'n_a', 'to': 'n_b',
                  'fromKey': None, 'toKey': None, 'fromLayer': 'L3', 'toLayer': 'L2' if n % 2 else 'L4',
                  'next': f'inspan edge e_{n:02d}', 'owner': 'ai'} for n in range(12)]
        folded = fold_report(report_of({'edges': {'status': 'checked', 'items': edges}}))['categories']['edges']['folded']
        self.assertEqual(folded['by'], {'type': {'depends_on': 8, 'implements': 4}, 'layers': {'L3->L2': 6, 'L3->L4': 6}})

    def test_digest_is_the_same_for_the_same_items_and_changes_with_them(self):
        one = report_of({'code': {'status': 'checked', 'items': [code_item(1), code_item(2)]}})
        again = report_of({'code': {'status': 'checked', 'items': [code_item(2), code_item(1)]}})
        moved = report_of({'code': {'status': 'checked', 'items': [code_item(1), code_item(2, 'changed')]}})
        self.assertEqual(one['digest'], again['digest'])
        self.assertNotEqual(one['digest'], moved['digest'])
        self.assertRegex(one['digest'], r'^[0-9a-f]{16}$')



def question_row(question_id, batch_id='b_x', state='open'):
    return {'questionId': question_id, 'batchId': batch_id, 'proposalId': 'prop_x', 'changeSetId': None,
            'batchState': 'not_applied', 'state': state, 'blocking': False, 'text': 'which holds?', 'sectionIds': [],
            'paths': [], 'relatedNodeIds': []}


class ConflictQuestionTests(ConflictCase):
    def test_a_conflict_that_cites_a_ledger_question_carries_it_and_counts_once(self):
        cited = entry(nodeIds=['n_ux_005'], readings=[reading('Only an admin cancels', 'art:src/cancel.py', here=True),
                                                      reading('The owner cancels too', 'sec_0123', 'q_cancel'),
                                                      reading('Nobody decided', 'ledger:q_gone', 'q_cancel')])
        self.assertEqual(cited_questions(cited), ['q_cancel', 'q_gone'])
        self.assertEqual(cited_questions(entry()), [])
        self.open_conflict(value=[cited])
        found = {'status': 'given', 'ledger': '/w/ledger-3.json', 'index': '/w/index.json', 'revision': 3,
                 'rows': [question_row('q_cancel'), question_row('q_other')]}
        report = open_items(self.project, questions=found)
        questions, conflicts = report['categories']['questions'], report['categories']['conflicts']
        self.assertEqual([item['questionId'] for item in questions['items']], ['q_other'])
        folded = {'questionId': 'q_cancel', 'batchId': 'b_x', 'conflictId': 'cf_transition', 'key': 'DOM-002'}
        self.assertEqual(questions['inConflicts'], [{**folded, 'owner': 'human', 'itemKey': item_key('questions', folded)}])
        self.assertIn(item_key('questions', folded), report['itemKeys'])
        self.assertEqual((report['counts']['questions'], report['counts']['conflicts']), (1, 1))
        # Counted once, but still unanswered: --fail-on questions fails on it alone (the person's).
        left, questions['items'] = questions['items'], []
        self.assertEqual(gate(report, ['questions'])['status'], 'failed')
        self.assertEqual(gate(report, ['questions'], owner='human')['status'], 'failed')
        self.assertEqual(gate(report, ['questions'], owner='ai')['status'], 'passed')
        # A baseline that holds its key knows it: it fails a gate only once it is new.
        self.assertEqual(gate(report, ['questions'], baseline={'digest': None, 'itemKeys': report['itemKeys']})['status'],
                         'passed')
        self.assertEqual(gate(report, ['questions'], baseline={'digest': None, 'itemKeys': []})['baseline'],
                         {'digest': None, 'known': 0, 'new': 1})
        questions['items'] = left
        item, = conflicts['items']
        relink = shlex.join(['inspan', 'bulk', 'link', '/w/ledger-3.json', 'b_x', '--proposal-file',
                             '<answered-proposal.json>', '--out', str(Path('/w/ledger-3-r4.json'))])
        self.assertEqual(item['owner'], 'human')
        self.assertEqual(item['questions'], [
            {'questionId': 'q_cancel', 'batchId': 'b_x', 'state': 'open', 'blocking': False, 'ledger': '/w/ledger-3.json',
             'relink': relink},
            {'questionId': 'q_gone', 'batchId': None, 'state': None, 'blocking': None, 'ledger': None, 'relink': None}])
        self.assertEqual(item['relink'], [relink])
        self.assertNotIn('citedQuestions', item)
        text = open_items_text(report)
        self.assertIn("[open: 3 readings, question q_cancel, question q_gone]", text)
        self.assertIn(f'    then relink: {relink}', text)
        self.assertIn('1 more listed under conflicts (the same decision): q_cancel in DOM-002 cf_transition', text)
        # Without a ledger the conflict still names the question, and nothing is folded.
        alone = open_items(self.project)['categories']['conflicts']['items'][0]
        self.assertEqual(([q['state'] for q in alone['questions']], alone['relink']), ([None, None], []))
        # Under the AI decider the folded question is the AI's like its conflict: a person's gate passes on it.
        with patch('inspan.core.ai_decisions.effective_decider', return_value='ai'):
            report = open_items(self.project, questions=found)
        questions = report['categories']['questions']
        [folded_entry] = questions['inConflicts']
        self.assertEqual((folded_entry['owner'], folded_entry['aiDecision'], folded_entry['decideVia']),
                         ('ai', True, 'proposal_ai_decisions'))
        self.assertEqual(report['categories']['conflicts']['items'][0]['owner'], 'ai')
        questions['items'] = []
        self.assertEqual(gate(report, ['questions'], owner='human')['status'], 'passed')
        self.assertEqual(gate(report, ['questions'], owner='ai')['status'], 'failed')
        self.assertEqual(gate(report, ['questions'])['status'], 'failed')


class ValidateSuggestedTests(unittest.TestCase):
    def test_suggested_edges_are_one_info_line_not_warnings(self):
        store = example_copy(self)
        for number in (1, 2):
            edge = json.loads((store / 'model/edges/e_001.json').read_text(encoding='utf-8'))
            edge.update(id=f'e_sugg_{number}', status='suggested', origin='ai')
            edge.pop('watchPaths', None)
            (store / f'model/edges/e_sugg_{number}.json').write_text(json.dumps(edge), encoding='utf-8')
        code, out, err = where_case.run('validate', '--project', store, '--fail-on', 'warning')
        result = json.loads(out)
        self.assertEqual(code, 1, err)  # the content-schema line is still a warning
        self.assertFalse([w for w in result['warnings'] if 'suggested edge' in w])
        self.assertEqual(result['suggestedEdges'], ['e_sugg_1', 'e_sugg_2'])
        self.assertEqual(result['info'], ['2 suggested Edges are not auto-propagation ground; confirm or reject them: '
                                          'inspan open-items --category edges (or the GUI Review tab)'])
        self.assertEqual(summarize_suggested(['e_x: suggested edge is not auto-propagation ground', 'other']),
                         (['other'], '1 suggested Edge is not auto-propagation ground; confirm or reject them: '
                                     'inspan open-items --category edges (or the GUI Review tab)', ['e_x']))
        self.assertEqual(summarize_suggested(['other']), (['other'], None, []))
        # The GUI counts the warnings validate prints.
        self.assertEqual(folded_warnings(['e_x: suggested edge is not auto-propagation ground', 'other']), 1)

if __name__ == '__main__':
    unittest.main()
