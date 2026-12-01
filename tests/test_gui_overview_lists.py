"""The Overview's ledger cards (stage P4): /api/bulk sends the first rows and the totals of the lists
`documents` and `questions`, made by the function those lists are made with (gui_find.find_list), and no
source map. The recent changes card reads the list `changes` itself (overview.mjs); its rows are tested there
and in tests/test_gui_history.py.

The stores are tests/gui_source_fixture.py's (every section and batch state, blocking and other questions)
and tests/gui_ledger_fixture.py's (a ledger at Core's limits: hundreds of documents and questions).

Rules 5f and 5g of the stage: Home's launchers documents and changes, and every "All N" of the Overview, are
the `total` of the list they open, and the Overview's first rows are that list's first rows (CountsAreTotals).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import os
import shlex
import unittest
from pathlib import Path
from unittest.mock import patch

import test_gui_source
from gui_ledger_fixture import ledger_fixture
from project_support import example_copy
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import overview as gui_overview
from inspan.gui import source as gui_source
from inspan.gui.overview import CARD_ROWS, BulkCache, OverviewCache, bulk_answer, bulk_payload, bulk_source_map, overview_payload
from inspan.core.model_store import StoreBusyError

CARDS = ('documents', 'questions')
TOTALS = {'indexedDocuments': ('documents', {'every': 'true'}), 'blockingQuestions': ('questions', {'blocking': 'true'}),
          'batchCount': ('batches', {})}


class CountsAreTotals:
    """What a person reads on Home and on the Overview is what the list a press opens counts and lists."""

    def assert_counts_are_totals(self):
        launchers = {launcher['key']: launcher for launcher in self.home(self.bulk)['launchers']}
        for key in ('documents', 'changes'):
            launcher = launchers[key]
            for number, opens in ((launcher['number'], launcher['opens']), (launcher['of'], launcher['ofOpens'])):
                if opens is not None:
                    self.assertEqual(self.list_of(**opens)['total'], number, f'Home: {key} {opens}')
        result = bulk_payload(self.ctx, self.bulk, BulkCache())['result']
        ids = lambda rows: [(row.get('batchId'), row['id']) for row in rows]  # noqa: E731  (a question's ID is its batch's own)
        for kind in CARDS:  # "All N ›" of the cards documents and questions opens the list of that kind
            whole = self.list_of(kind=kind)
            self.assertEqual(result[kind]['total'], whole['total'], f'Overview: All N of {kind}')
            self.assertEqual(ids(result[kind]['rows']), ids(whole['rows'][:CARD_ROWS]), f'Overview: the first rows of {kind}')
        for name, (kind, arguments) in TOTALS.items():
            self.assertEqual(result[name], self.list_of(kind=kind, **arguments)['total'], f'Overview: {name}')
        # The recent changes card reads the list `changes` itself (overview.mjs): its "All N ›" is Home's recent changes.
        recent, whole = self.list_of(kind='changes', limit=str(CARD_ROWS)), self.list_of(kind='changes')
        self.assertEqual(recent['total'], launchers['changes']['number'])
        self.assertEqual(ids(recent['rows']), ids(whole['rows'][:CARD_ROWS]))
        # Its command prints what it draws: `inspan log --limit CARD_ROWS`. Its entries with a record
        # file are the card's rows; all its entries are, when the list's own head names a command (every entry has a
        # record file). The page shows the command only then (overview.mjs paintRecent).
        command = shlex.split(overview_payload(self.ctx, OverviewCache())['gui']['cli']['log'])
        self.assertEqual(command[:4], ['inspan', 'log', '--limit', str(CARD_ROWS)])
        printed = test_gui_source.run_cli(command[1:])['items']
        recorded = [item['changeSetId'] for item in printed if item['source'] == 'changeset']
        self.assertEqual(recorded, [row['id'] for row in recent['rows']][:len(recorded)])
        if recent['head']['cli'] is not None:
            self.assertEqual([item['changeSetId'] for item in printed], [row['id'] for row in recent['rows']])
        self.assertEqual(launchers['documents']['number'], result['documents']['total'], "Home's documents and the Overview's are one number")
        return launchers


class LedgerCardTests(CountsAreTotals, test_gui_source.SourceCase):
    """The cards of the fixture store: every row and total is the list's."""

    def answer(self, cache=None):
        return bulk_payload(self.ctx, self.bulk, cache if cache is not None else BulkCache())

    def assert_lists(self, result):
        """Each card holds its list's first page and total, each count the total of the list it names."""
        for kind in CARDS:
            self.assertEqual(result[kind], self.list_of(kind=kind, limit=str(CARD_ROWS)), kind)
            self.assertLessEqual(len(result[kind]['rows']), CARD_ROWS)
        for name, (kind, arguments) in TOTALS.items():
            self.assertEqual(result[name], self.list_of(kind=kind, **arguments)['total'], name)

    def test_the_cards_hold_the_first_rows_and_totals_of_their_lists(self):
        result = self.answer()['result']
        self.assert_lists(result)
        documents, questions = result['documents'], result['questions']
        self.assertEqual((documents['total'], result['indexedDocuments']), gui_source.documents_numbers(self.ctx, self.ctx.cache.current(), self.bulk)[:2],
                         "Home's documents launcher counts the same documents")
        self.assertTrue(documents['rows'] and questions['rows'], 'the fixture has open documents and recorded questions')
        opened = [row['open'] for row in documents['rows']]
        self.assertEqual(opened, sorted(opened, reverse=True), 'most open sections first')
        self.assertTrue(all(row['open'] for row in documents['rows']), 'the default view: documents with an open section')
        blocking = [row['blocking'] for row in questions['rows']]
        self.assertEqual(blocking, sorted(blocking, reverse=True), 'blocking first')
        self.assertEqual(result['blockingQuestions'], sum(blocking), 'every question of the fixture is on the card')
        self.assertIsNone(documents['head']['unavailable'])
        self.assertEqual(result['assumptions'], {'total': 0, 'rows': []}, 'no Proposal of the fixture assumed anything')

    def test_home_and_the_overview_count_what_their_lists_list(self):
        launchers = self.assert_counts_are_totals()
        self.assertGreater(launchers['documents']['number'], 0)
        self.assertGreater(launchers['changes']['number'], 0)

    def test_every_list_of_the_answer_is_of_one_snapshot(self):
        real, calls = gui_overview.first_rows, []

        def moved_once(*arguments, **keywords):
            result, gui = real(*arguments, **keywords)
            calls.append(arguments[3])
            if len(calls) == 2:  # the model changed between the first two lists of the first attempt
                gui = {**gui, 'generation': gui['generation'] + 1}
            return result, gui
        with patch.object(gui_overview, 'first_rows', moved_once):
            result = self.answer()['result']
        self.assertEqual(len(calls), 2 * len(CARDS + tuple(TOTALS)), 'made again, all five lists of one snapshot')
        self.assert_lists(result)

        def always_moving(*arguments, **keywords):
            result, gui = real(*arguments, **keywords)
            calls.append(arguments[3])
            return result, {**gui, 'generation': len(calls)}
        with patch.object(gui_overview, 'first_rows', always_moving), self.assertRaises(StoreBusyError):
            self.answer()

    def test_the_answer_sends_no_source_map_and_the_map_is_still_read_where_it_is_used(self):
        with patch.object(gui_overview, 'source_map', wraps=gui_overview.source_map) as mapped:
            cache = BulkCache()
            answer = self.answer(cache)
            self.assertFalse({'map', 'batches'} & set(answer['result']), 'neither the source map nor the batch table is sent')
            self.assertNotIn('mapCli', answer['gui'])
            computed = mapped.call_count
            # Home's `ids` of a document, the search and /api/bulk/nodes read the map from the same cache.
            data, cached = bulk_source_map(self.ctx, self.bulk, cache)
            self.assertEqual(len(data['files']), self.list_of(kind='documents', every='true')['total'])
            node = gui_overview.bulk_node_payload(self.ctx, self.bulk, cache, self.made['cited'])['result']
            self.assertTrue(node['known'])
            self.assertEqual(mapped.call_count, max(computed, 1), 'computed once, then read from the kept map')
            self.assertTrue(self.answer(cache)['gui']['cached'], 'the status and the lists kept')

    def test_the_answer_is_cached_only_when_it_made_nothing(self):
        cache = BulkCache()
        ledger, index, raw = gui_overview._bulk_documents(self.bulk)[2:]
        self.assertFalse(cache.status(self.ctx, ledger, index, raw)[-1])  # the status kept before any list was made
        self.assertFalse(self.answer(cache)['gui']['cached'], 'this answer made the lists')
        self.assertTrue(self.answer(cache)['gui']['cached'], 'the status and every list kept')

    def test_without_a_ledger_the_answer_says_how_to_start_with_one(self):
        answer = bulk_payload(self.ctx, None)
        self.assertIsNone(answer['result'])
        listed = gui_find.find_list(self.ctx, {'kind': 'documents'}, None, None, None)['result']
        self.assertEqual(answer['gui']['unavailable'], listed['head']['unavailable'], "the lists' own words")
        self.assertIsNone(listed['total'])
        unavailable = answer['gui']['unavailable']
        self.assertEqual(unavailable['state'], 'no_ledger')
        self.assertIn('--ledger', unavailable['cli'])
        self.assertIn('--index', unavailable['cli'])

    def test_a_ledger_the_lists_cannot_read_leaves_the_status_and_says_why(self):
        def broken(*arguments, **keywords):
            raise ValueError('a source map this test refuses')
        with patch.object(gui_overview.BulkCache, 'get', broken):
            result = self.answer()['result']
        self.assertEqual(result['progress'], self.answer()['result']['progress'], 'the status is read as before')
        for kind in CARDS:
            card = result[kind]
            self.assertEqual((card['total'], card['rows']), (None, []))
            self.assertEqual(card['head']['unavailable']['state'], 'ledger_unreadable')
            self.assertIn('refuses', card['head']['unavailable']['error']['message'])
        self.assertEqual((result['indexedDocuments'], result['blockingQuestions'], result['batchCount']), (None, None, None))
        self.assertIsNone(result['assumptions'])

    def test_the_route_answers_an_unreadable_ledger_and_leaves_store_errors_to_the_request(self):
        """GET /api/bulk (bulk_answer): a ledger that cannot be read is result null and gui.unavailable, the lists'
        shape; the start-up check (bulk_payload) still raises, and a busy store stays STORE_BUSY (retried by the page)."""
        self.assertEqual(bulk_answer(self.ctx, self.bulk, BulkCache())['result']['progress'], self.answer()['result']['progress'])
        self.assertIsNone(bulk_answer(self.ctx, None, BulkCache())['result'])
        gone = (self.bulk[0].with_name('gone.json'), *self.bulk[1:])
        with self.assertRaisesRegex(ValueError, 'input file not found'):
            bulk_payload(self.ctx, gone)
        answer = bulk_answer(self.ctx, gone, BulkCache())
        self.assertIsNone(answer['result'])
        self.assertEqual(answer['gui']['unavailable'], {'state': 'ledger_unreadable', 'cli': None, 'error': {
            'code': 'INVALID_INPUT', 'message': f'input file not found: {gone[0]}', 'action': 'fix_input',
            'retryable': False}})
        self.assertIn('gone.json', answer['gui']['cli'])
        with patch.object(gui_overview, 'bulk_payload', side_effect=StoreBusyError('busy')), self.assertRaises(StoreBusyError):
            bulk_answer(self.ctx, self.bulk, BulkCache())

    def test_a_ledger_the_store_refuses_is_unreadable_with_the_clis_error_and_other_steps_stay_errors(self):
        """JSON that decode_json refuses (duplicate key, NaN, too deep, lone surrogate) and an OS error reading the file
        are ledger_unreadable with the error object `inspan bulk status` prints for them (STORE_ERROR); an error of a
        step after reading the two documents (the status's model read, the lists) is not labelled ledger_unreadable."""
        ledger = self.bulk[0]
        before = ledger.read_bytes()
        self.addCleanup(ledger.write_bytes, before)
        for text, message in (('{"kind": "ledger", "kind": "ledger"}', 'duplicate JSON key'), ('{"a": NaN}', 'non-JSON number'),
                              ('[' * 1000000 + ']' * 1000000, 'nesting too deep'), ('{"a": "\\ud800"}', 'lone surrogate')):
            with self.subTest(message):
                ledger.write_text(text, encoding='utf-8')
                answer = bulk_answer(self.ctx, self.bulk, BulkCache())
                self.assertIsNone(answer['result'])
                unavailable = answer['gui']['unavailable']
                self.assertEqual((unavailable['state'], unavailable['error']['code']), ('ledger_unreadable', 'STORE_ERROR'))
                self.assertIn(message, unavailable['error']['message'])
        ledger.write_bytes(before)
        if os.name == 'posix' and os.geteuid() != 0:  # a file the OS will not open: STORE_ERROR, as the CLI says it
            os.chmod(ledger, 0)
            self.addCleanup(os.chmod, ledger, 0o644)
            error = bulk_answer(self.ctx, self.bulk, BulkCache())['gui']['unavailable']['error']
            self.assertEqual(error['code'], 'STORE_ERROR')
            self.assertIn('Permission denied', error['message'])
            os.chmod(ledger, 0o644)
        with patch.object(gui_overview.BulkCache, 'status', side_effect=OSError('the model folder went away')), \
                self.assertRaisesRegex(OSError, 'model folder'):
            bulk_answer(self.ctx, self.bulk, BulkCache())
        with patch.object(gui_overview, 'bulk_lists', side_effect=ValueError('a list refused')), self.assertRaisesRegex(ValueError, 'refused'):
            bulk_answer(self.ctx, self.bulk, BulkCache())

    def test_the_start_up_check_makes_no_list(self):
        with patch.object(gui_overview, 'bulk_lists', wraps=gui_overview.bulk_lists) as lists:
            answer = bulk_payload(self.ctx, self.bulk)
        self.assertEqual(lists.call_count, 0)
        self.assertFalse(set(CARDS) & set(answer['result']))
        self.assertEqual(answer['result']['progress'], self.answer()['result']['progress'])

    def test_a_kept_reading_of_the_two_files_is_the_same_reading(self):
        first = gui_overview._bulk_documents(self.bulk)
        again = gui_overview._bulk_documents(self.bulk)
        self.assertIs(again[2], first[2])
        self.assertIs(again[3], first[3])
        self.bulk[0].write_bytes(self.bulk[0].read_bytes() + b'\n')
        changed = gui_overview._bulk_documents(self.bulk)
        self.assertIsNot(changed[2], first[2], 'other bytes are read again')
        self.assertEqual(changed[2], first[2])
        self.assert_lists(self.answer()['result'])


class LargeLedgerCardTests(CountsAreTotals, test_gui_source.SourceCase):
    """A ledger at Core's limits: the cards stay ten rows and a few kilobytes, their totals count every row."""

    def setUp(self):
        super(test_gui_source.SourceCase, self).setUp()
        self.store = example_copy(self)
        self.made = ledger_fixture(self.store, documents=300, nodes=600, questions=300)
        self.project, self.app, self.bulk = self.store, self.store.parent, self.made['bulk']
        self.reread()

    def test_the_cards_do_not_grow_with_the_ledger(self):
        answer = bulk_payload(self.ctx, self.bulk, BulkCache())
        result = answer['result']
        for kind in CARDS:
            self.assertEqual(result[kind], self.list_of(kind=kind, limit=str(CARD_ROWS)), kind)
            self.assertEqual(len(result[kind]['rows']), CARD_ROWS, kind)
        self.assertEqual(result['questions']['total'], 300)
        self.assertEqual(result['blockingQuestions'], self.list_of(kind='questions', blocking='true')['total'])
        self.assertEqual(result['indexedDocuments'], self.list_of(kind='documents', every='true')['total'])
        self.assertGreaterEqual(result['indexedDocuments'], 300)
        self.assertTrue(all(row['blocking'] for row in result['questions']['rows']), 'blocking first: 150 of the 300 block')
        # The assumptions: every one counted, ten rows in the order of the list `batches`, each text cut as the lists cut it.
        data, _ = bulk_source_map(self.ctx, self.bulk, BulkCache())
        assumed = result['assumptions']
        self.assertEqual(assumed['total'], sum(len(batch['assumptions']) for batch in data['batches']))
        self.assertGreaterEqual(assumed['total'], 2, 'the fixture has two long assumptions')
        self.assertEqual(len(assumed['rows']), min(CARD_ROWS, assumed['total']))
        order = [row['id'] for row in self.list_of(kind='batches')['rows']]
        expected = [(batch_id, number) for batch_id in order
                    for number in range(1, len(next(b for b in data['batches'] if b['batchId'] == batch_id)['assumptions']) + 1)]
        self.assertEqual([(row['batchId'], row['number']) for row in assumed['rows']], expected[:CARD_ROWS])
        self.assertTrue(all(len(row['text']) <= gui_source.TEXT_CHARS for row in assumed['rows']), 'a text of 20,000 characters is cut')
        self.assertTrue(all(row['first'] and row['documents'] >= 1 for row in assumed['rows']))
        self.assertLess(len(gui_api.json_body(answer)), 32000, 'texts of 20,000 characters and paths of 300 are cut as the lists cut them')

    def test_home_and_the_overview_count_what_their_lists_list(self):
        launchers = self.assert_counts_are_totals()
        self.assertGreater(launchers['documents']['of'], 2 * CARD_ROWS, 'more documents than a card holds')


if __name__ == '__main__':
    unittest.main()
