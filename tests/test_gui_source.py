"""Sources in Focus (stage P4): the source line, the Source lens, document Focus, batch Focus and the lists of the ledger.

The numbers must be true. The source line's batch is counted here a second time straight from the ChangeSet
record files and the ledger file; the last-ChangeSet line and "이력 N" from Core's HistoryQuery; the lists
`documents`, `batches` and `questions` from `ledger.source_map` and from the CLI their heads name. The store
is tests/gui_source_fixture.py's: every section state, every batch state, a Node of two batches, an
approximate one, one outside the ledger, a rolled-back attempt, a journal-only entry and a revert.
ChangeSet Focus and the list `changes` are tests/test_gui_history.py's. source-contract.json holds the
page to the same answers (ContractTests).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import contextmanager
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote, urlencode

from gui_ledger_fixture import ledger_fixture
from gui_source_fixture import UX, source_store
from project_support import example_copy
from test_cli import CLI
from test_gui_focus import tree
from test_gui_home import HomeCase, numbers_that_open_lists
from test_gui_review import shape
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import history as gui_history
from inspan.gui import overview as gui_overview
from inspan.gui import search as gui_search
from inspan.gui import server as gui_server
from inspan.gui import source as gui_source
from inspan.core.apply_engine import apply_changeset
from inspan.core.query import LAYERS, ModelQuery, NotFoundError
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.node_trash import prepare_node_deletion
from inspan.intake.ledger import citation_targets, decide, expected_change_set_id, link_batch, rebase_ledger, source_map
from inspan.core.model_store import encode_json
from inspan.code.scanner import inventory_index, scan_inventory

CONTRACT = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/source-contract.json'
# The ledger at Core's limits of BoundsTests and of the contract's samples (gui_ledger_fixture): a Node cited from 30
# documents, 120 more Nodes in its first document, an approximate Node with a best section, five operation groups.
LIMITS = {'documents': 300, 'nodes': 600, 'questions': 300, 'wide': 30, 'crowd': 120, 'guess': True,
          'actions': ('update', 'transition', 'restore', 'delete')}
OPEN = ('pending', 'batched', 'deferred')
LIVE = ('applied', 'verified')
WRITES = ('create', 'update', 'transition', 'restore', 'repair')


def creating_batches(store, ledger):
    """{Node ID: (creating ChangeSet ID, batch ID or None)}: counted from the record files and the ledger file alone.

    The ChangeSet that created a Node is the newest applied or verified record with a create operation on it;
    its batch is the batch that links the Proposal it was compiled from, or one that dropped that Proposal.
    """
    newest = {}
    for path in sorted((Path(store) / 'changes').glob('*.json')):
        change = json.loads(path.read_text(encoding='utf-8'))
        if change['status'] not in LIVE:
            continue
        stamp = (change.get('appliedAt') or change['createdAt'], change['id'])
        for op in change['operations']:
            if op['entity'] == 'node' and op['action'] == 'create' and newest.get(op['targetId'], (('', ''),))[0] < stamp:
                newest[op['targetId']] = (stamp, change['id'])
    proposals = {}
    for batch in ledger['batches']:
        for proposal_id in batch.get('retiredProposalIds', ()):
            proposals.setdefault(proposal_id, batch['batchId'])
    for batch in ledger['batches']:
        if batch['proposalId']:
            proposals[batch['proposalId']] = batch['batchId']
    batches = {expected_change_set_id(proposal_id): batch_id for proposal_id, batch_id in proposals.items()}
    return {node_id: (change_id, batches.get(change_id)) for node_id, (_, change_id) in newest.items()}


@contextmanager
def counted_maps():
    """Calls of Core's source map where the server computes it: the shared BulkCache (gui_overview) and gui_source on a context without one."""
    with patch.object(gui_overview, 'source_map', wraps=source_map) as shared, patch.object(gui_source.ledger_module, 'source_map', wraps=source_map) as own:
        yield SimpleNamespace(shared=shared, own=own, count=lambda: shared.call_count + own.call_count)


def every_entry(history, **narrow):
    found, offset = [], 0
    while True:
        page = history.list_changes(limit=100, offset=offset, **narrow)
        found += page['items']
        if not page['hasMore']:
            return found
        offset += 100


def newest_write(history, node_id):
    """(ChangeSet ID, action) of the newest committed entry of Core's history whose operations wrote the Node's record."""
    for item in every_entry(history):
        if item['executionStatus'] != 'committed':
            continue
        actions = [op['action'] for op in item['operations'] if op['entity'] == 'node' and op['targetId'] == node_id and op['action'] in WRITES]
        if actions:
            return item['changeSetId'], actions[-1]
    return None, None


def own_documents(store, index):
    """{Node ID: {document ID}} of the sections a Node operation of the Node cites: counted from the record files and the index alone.

    The operations are those of the live records no live record reverts (Node create, update, transition and restore with
    `sourceRefs`); a reference names a section, or every section of a file (`scan:f_…`), as Core reads it (citation_targets).
    """
    files = {section['id']: section['fileId'] for section in index['sections']}
    targets = citation_targets(index)
    changes = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((Path(store) / 'changes').glob('*.json'))]
    undone = {change['reverts'] for change in changes if change.get('reverts') and change['status'] in LIVE}
    found = {}
    for change in changes:
        if change['status'] not in LIVE or change['id'] in undone:
            continue
        for op in change['operations']:
            if op['entity'] == 'node' and op['action'] in ('create', 'update', 'transition', 'restore'):
                for ref in op.get('sourceRefs', ()):
                    for section_id in targets.get(ref.split(None, 1)[0], ()):
                        found.setdefault(op['targetId'], set()).add(files[section_id])
    return found


def assert_first_documents(case, node_ids):
    """Every source line of `node_ids` names first a document the Node cites when it cites any of its batch's: one its own
    operation cites, then one of its other documents of the source map, path order only when it names none of them; and
    its citation word is true of that document. Returns how many lines name a batch."""
    found = case.source_map()
    index = json.loads(case.bulk[1].read_text(encoding='utf-8'))
    own = own_documents(case.project, index)
    batches = {batch['batchId']: batch['fileIds'] for batch in found['batches']}
    paths = {item['fileId']: item['path'] for item in found['files']}
    homes = {section['id']: section['fileId'] for section in found['sections']}
    counted = 0
    for node_id in node_ids:
        line = case.source(node_id)['line']
        if line['state'] != 'source':
            continue
        counted += 1
        documents = set(batches[line['batch']['id']])
        entry = found['nodes'].get(node_id) or {'exact': [], 'fileIds': []}
        named = set(entry['fileIds'])
        cites = next(chosen for chosen in (own.get(node_id, set()) & documents, named & documents, documents) if chosen)
        first = min(cites, key=lambda file_id: (paths[file_id], file_id))
        case.assertEqual((line['documents']['first']['id'], line['documents']['total']), (first, len(documents)), node_id)
        exact = {homes[item['sectionId']] for item in entry['exact']}
        case.assertEqual(line['citation'], 'exact' if first in exact else 'approximate' if first in named else 'none', node_id)
    return counted


def rows_of(value):
    """The rows of an answer: every item of every list in it."""
    if isinstance(value, dict):
        return sum(rows_of(item) for item in value.values())
    if isinstance(value, list):
        return len(value) + sum(rows_of(item) for item in value)
    return 0


def run_cli(words):
    printed = subprocess.run([*CLI, *words], capture_output=True, text=True, encoding='utf-8')
    return json.loads(printed.stdout)


def at_field(value, field):
    """The number at `field` of a printed answer: a dotted path; `name[key=value]` is the item of the list `name` whose `key` is `value`."""
    for part in field.split('.'):
        name, _, pick = part.partition('[')
        value = value[name]
        if pick:
            key, _, wanted = pick.rstrip(']').partition('=')
            [value] = [item for item in value if item[key] == wanted]
    return len(value) if isinstance(value, list) else value


class SourceCase(HomeCase):
    """A copy of tests/fixtures/minimal with the store of gui_source_fixture.source_store and a server context that has its ledger."""

    def setUp(self):
        super().setUp()
        self.made = source_store(self)
        self.bulk = self.made['bulk']
        self.reread()

    def reread(self):
        ctx = super().reread()
        ctx.bulk, ctx.bulk_cache = getattr(self, 'bulk', None), getattr(self, 'bulk_cache', None)  # as gui_server.App sets them
        return ctx

    def list_of(self, bulk=None, **arguments):
        return gui_find.find_list(self.ctx, arguments, self.overview, bulk or self.bulk, self.bulk_cache)['result']

    def source(self, node_id):
        return gui_source.focus_source(self.ctx, node_id)['result']

    def doc(self, file_id):
        return gui_source.focus_doc(self.ctx, file_id)['result']

    def batch(self, batch_id):
        return gui_source.focus_batch(self.ctx, batch_id)['result']

    def ledger(self):
        return json.loads(self.bulk[0].read_text(encoding='utf-8'))

    def source_map(self):
        ledger, index = (json.loads(path.read_text(encoding='utf-8')) for path in self.bulk)
        return source_map(ledger, index, project=self.project)

    def file_of(self, path):
        return self.made['files'][path]

    def every_group_row(self, ask, **arguments):
        """Every row of a group route, in pages of 7: the pages cover it once, and `total` is their number."""
        whole = ask(**arguments)['result']
        rows, offset = [], 0
        while offset <= whole['total']:
            page = ask(**arguments, offset=str(offset), limit='7')['result']
            self.assertEqual((page['total'], page['offset'], page['limit']), (whole['total'], offset, 7), arguments)
            self.assertLessEqual(len(page['rows']), 7)
            rows += page['rows']
            offset += 7
        self.assertEqual(len(rows), whole['total'], arguments)
        self.assertEqual(rows[:gui_find.PAGE], whole['rows'], arguments)
        return rows


class SourceLineTests(SourceCase):
    def test_the_source_line_of_every_node_is_the_batch_whose_expected_changeset_created_it(self):
        counted = creating_batches(self.project, self.ledger())
        made = self.made
        self.assertEqual({made[name]: counted.get(made[name], (None, None))[1] for name in ('cited', 'plain', 'manual', 'auto', 'journaled')},
                         {made['cited']: 'b_one', made['plain']: 'b_one', made['manual']: None, made['auto']: None, made['journaled']: None},
                         'the fixture holds the cases: two from a batch, one outside the ledger, one without approval, one whose record is gone')
        for node_id in made['nodes']:
            line = self.source(node_id)['line']
            change_id, batch_id = counted.get(node_id, (None, None))
            self.assertEqual(line['change']['id'] if line['change'] else None, change_id, node_id)
            self.assertEqual(line['batch']['id'] if line['batch'] else None, batch_id, node_id)
            self.assertEqual(line['state'], 'source' if batch_id else 'not_from_ledger', node_id)
            self.assertEqual((line['cli'], line['error']), (None, None), node_id)
            if batch_id:
                states = {batch['batchId']: batch['state'] for batch in self.source_map()['batches']}
                self.assertEqual(line['batch']['state'], states[batch_id])
        line = self.source(made['cited'])['line']
        self.assertEqual((line['citation'], line['documents']), ('exact', {'total': 1, 'first': {'id': self.file_of('DESIGN.md'), 'path': 'DESIGN.md'}}))
        self.assertEqual(self.source(made['plain'])['line']['citation'], 'approximate', 'a Node of the batch that cites none of its sections')
        self.assertEqual(self.source(made['manual'])['line']['citation'], 'none')
        # The two cases of not_from_ledger the page words apart: a record no batch expects, and no record at all.
        self.assertEqual(self.source(made['manual'])['line']['change']['id'], made['manual_change'])
        self.assertEqual((self.source(made['journaled'])['line']['state'], self.source(made['journaled'])['line']['change']), ('not_from_ledger', None))

    def test_the_first_document_of_the_line_is_one_the_node_cites(self):
        # The first document of the line is one the Node was made from (its own citation first), never the first
        # path of its batch only. b_rules is shaped as the dataset's batch of three rule documents: front and mobile cite a later one.
        made = self.made
        self.assertEqual(assert_first_documents(self, made['nodes']), 5, 'n_cited, n_plain and the three Nodes of b_rules')
        for name in ('front', 'mobile', 'api'):
            line = self.source(made[name])['line']
            self.assertEqual((line['batch']['id'], line['documents']['total'], line['documents']['first']['path'], line['citation']),
                             ('b_rules', 3, f'rules/{name}.md', 'exact'), name)
        self.assertEqual(self.source(made['plain'])['line']['documents']['first']['path'], 'DESIGN.md')

    def test_the_first_document_is_an_own_citation_then_another_document_of_the_node_then_the_first_path(self):
        # The order of the line's documents (contract 3.1) and the citation word of the first one.
        files = {name: {'path': f'{name[2:]}.md'} for name in ('f_a', 'f_m', 'f_y', 'f_z', 'f_q')}
        sections = {f's_{name[2:]}': {'fileId': name} for name in files}
        batch = {'fileIds': ['f_a', 'f_m', 'f_y', 'f_z'], 'state': 'reflected'}

        def line(exact, file_ids, cited=()):
            tables = SimpleNamespace(files=files, sections=sections, batches={'b_x': batch}, of_change={'chg_x': 'b_x'},
                                     data={'nodes': {'n_x': {'exact': exact, 'approx': None, 'fileIds': file_ids}}})
            found = gui_source.source_line(self.ctx, tables, None, {'id': 'chg_x', 'appliedAt': None}, 'n_x', cited)
            return found['documents']['first']['id'], found['documents']['total'], found['citation']
        through = {'sectionId': 's_y', 'artifactIds': ['a_x']}
        self.assertEqual(line([{'sectionId': 's_z'}, through], ['f_y', 'f_z']), ('f_z', 4, 'exact'), 'its own citation first')
        self.assertEqual(line([{'sectionId': 's_z', 'artifactIds': ['a_x']}, through], ['f_y', 'f_z'], {'s_z'}), ('f_z', 4, 'exact'),
                         'a section its own operation and a file both cite is its own')
        self.assertEqual(line([through], ['f_m', 'f_y']), ('f_m', 4, 'approximate'), 'then its other documents, the word of the first')
        self.assertEqual(line([through], ['f_y']), ('f_y', 4, 'exact'), 'a document reached through a file is cited exactly')
        self.assertEqual(line([{'sectionId': 's_q'}], ['f_q']), ('f_a', 4, 'none'), 'the first path when it cites none of the batch')

    def test_documents_are_in_path_order_whatever_their_ids(self):
        # server-defence-6 and -7: the source line's first document and the document groups of the lens, of batch Focus and of the
        # narrowed pages (document_groups) come in path order (code point), then ID, never in the order of their IDs.
        files = {'f_a': {'path': 'docs/z.md', 'classification': 'design'}, 'f_b': {'path': 'docs/a.md', 'classification': 'design'},
                 'f_c': {'path': 'docs/a.md', 'classification': 'design'}}
        sections = {'s_1': {'fileId': 'f_a'}, 's_2': {'fileId': 'f_c'}, 's_3': {'fileId': 'f_b'}}
        position = {'s_1': 0, 's_2': 1, 's_3': 2}
        tables = SimpleNamespace(files=files, sections=sections, in_index_order=lambda ids: sorted(ids, key=position.get),
                                 batches={'b_x': {'fileIds': ['f_a', 'f_b', 'f_c'], 'state': 'reflected'}}, of_change={'chg_x': 'b_x'},
                                 data={'nodes': {}})
        self.assertEqual(gui_source.document_groups(tables, ['s_1', 's_2', 's_3']), [('f_b', ['s_3']), ('f_c', ['s_2']), ('f_a', ['s_1'])])
        line = gui_source.source_line(self.ctx, tables, None, {'id': 'chg_x', 'appliedAt': None}, 'n_x')
        self.assertEqual(line['documents'], {'total': 3, 'first': {'id': 'f_b', 'path': 'docs/a.md'}}, 'a Node the source map does not name')

    def test_the_creating_changeset_is_the_newest_live_record_that_creates_the_node(self):
        # Core never writes two live records that create one Node; a store edited by hand can hold them. The newest
        # live one is the creating ChangeSet (as gui_review.creating_changesets finds an Edge's), a failed one is none.
        record = json.loads((self.project / 'changes' / f'{self.made["one"]}.json').read_text(encoding='utf-8'))
        for status, expected in (('failed', self.made['one']), ('applied', 'chg_written_by_hand')):
            later = {**record, 'id': 'chg_written_by_hand', 'status': status, 'appliedAt': '2099-01-01T00:00:00Z'}
            (self.project / 'changes' / 'chg_written_by_hand.json').write_bytes(encode_json(later))
            self.reread()
            self.assertEqual(creating_batches(self.project, self.ledger())[self.made['cited']][0], expected, status)
            self.assertEqual(self.source(self.made['cited'])['line']['change']['id'], expected, status)

    def test_the_last_line_is_the_newest_committed_changeset_that_wrote_the_nodes_record(self):
        history = HistoryQuery(self.project)
        for node_id in self.made['nodes']:
            last = self.source(node_id)['last']
            change_id, action = newest_write(history, node_id)
            self.assertEqual((last['change']['id'], last['change']['action']) if last['change'] else (None, None), (change_id, action), node_id)
            if change_id:
                item = next(entry for entry in every_entry(history) if entry['changeSetId'] == change_id)
                self.assertEqual(last['change']['executionStatus'], 'committed')
                self.assertEqual(last['approval'], {name: item['approval'].get(name) for name in ('status', 'approvedBy', 'approvedAt', 'approvedVia')})
        made = self.made
        self.assertEqual(self.source(made['cited'])['last']['change']['id'], made['two'], 'the update of batch b_two, not the review link that names it')
        self.assertEqual(self.source(made['journaled'])['last']['change']['id'], made['journal'], 'a journal-only entry wrote it')
        self.assertEqual(self.source(made['auto'])['last']['approval']['status'], 'not_required')

    def test_the_last_line_of_a_node_last_written_by_a_transition_or_a_restore_names_that_changeset(self):
        # server-defence-9: n_plain's newest write is a lifecycle transition, n_manual's a restore after a delete (gui_source_fixture).
        made = self.made
        history = HistoryQuery(self.project)
        for name, change, action in (('plain', 'transition', 'transition'), ('manual', 'restore', 'restore')):
            last = self.source(made[name])['last']['change']
            self.assertEqual((last['id'], last['action']), (made[change], action), name)
            self.assertEqual((last['id'], last['action']), newest_write(history, made[name]), name)
        self.assertEqual(self.source(made['manual'])['line']['change']['id'], made['manual_change'], 'a restore does not create the Node')

    def test_the_number_of_entries_of_a_node_is_what_log_node_prints(self):
        history = HistoryQuery(self.project)
        for node_id in self.made['nodes']:
            self.assertEqual(self.list_of(kind='changes', node=node_id, limit='1')['total'], history.list_changes(node_id=node_id, limit=1)['total'], node_id)
        found = self.list_of(kind='changes', node=self.made['cited'])
        words = shlex.split(found['head']['cli'])
        self.assertEqual(words[1:4], ['log', '--node', self.made['cited']])
        self.assertEqual(at_field(run_cli(words[1:]), found['head']['field']), found['total'])
        self.assertGreaterEqual(found['total'], 3, 'created, updated and linked')

    def test_the_lens_parts_are_own_citations_citations_through_a_file_and_the_approximate_origin(self):
        made, sections = self.made, self.made['sections']
        lens = self.source(made['cited'])['lens']
        ids = lambda part: [row['id'] for group in part['groups'] for row in group['rows']]  # noqa: E731
        self.assertEqual((ids(lens['own']), ids(lens['file']), lens['approximate']), ([sections['담기'], sections['결제']], [sections['빼기']], None))
        self.assertEqual([(lens[part]['sections'], lens[part]['documents']) for part in ('own', 'file')], [(2, 1), (1, 1)])
        entry = {item['sectionId']: item for item in self.source_map()['nodes'][made['cited']]['exact']}
        self.assertIn('artifactIds', entry[sections['담기']], 'the case: the file cites 담기 too, which n_cited cites itself (one exact entry)')
        for part, total in (('own', 2), ('file', 1)):
            self.assertEqual(gui_source.focus_source_group(self.ctx, made['cited'], part=part)['result']['total'], total, part)
        self.assertEqual([(row['id'], row['creating']) for row in lens['batches']['rows']], [('b_one', True), ('b_two', False)])
        self.assertEqual([(row['id'], row['batchId'], row['blocking']) for row in lens['questions']['rows']],
                         [('q_same', 'b_one', True), ('q_one', 'b_one', False)], 'the questions of the creating batch')
        self.assertEqual((lens['questions']['total'], lens['questions']['blocking']), (2, 1))
        entry = self.source_map()['nodes'][made['cited']]
        self.assertEqual(sorted(ids(lens['own']) + ids(lens['file'])), sorted(item['sectionId'] for item in entry['exact']))
        plain = self.source(made['plain'])['lens']
        self.assertEqual((plain['own']['sections'], plain['file']['sections']), (0, 0))
        approx = self.source_map()['nodes'][made['plain']]['approx']
        self.assertEqual((plain['approximate']['batch'], plain['approximate']['best'], plain['approximate']['score']),
                         (approx['batchId'], approx['bestSectionId'], approx['score']))
        self.assertEqual(ids(plain['approximate']), [sections['담기'], sections['빼기']], "the batch's sections of its documents")
        self.assertEqual([row['others'] for row in plain['approximate']['groups'][0]['rows']], [1, 1], 'n_cited cites both')
        for node_id in (made['cited'], made['plain']):
            for part in gui_source.PARTS:
                ask = lambda **arguments: gui_source.focus_source_group(self.ctx, node_id, **arguments)  # noqa: E731
                rows = self.every_group_row(ask, part=part)
                found = self.source(node_id)['lens'][part]
                self.assertEqual([row['id'] for row in rows], ids(found) if found else [], (node_id, part))
                for file_id in {row['document']['id'] for row in rows}:
                    narrow = self.every_group_row(ask, part=part, document=file_id)
                    self.assertEqual([row['id'] for row in narrow], [row['id'] for row in rows if row['document']['id'] == file_id])

    def test_the_lens_carries_at_most_groups_max_document_groups_and_counts_every_one(self):
        # server-defence-8: the cap of the lens's lines, own first, then file, then approximate; counts stay whole.
        whole = self.source(self.made['cited'])['lens']
        self.assertEqual([len(whole[part]['groups']) for part in ('own', 'file')], [1, 1])
        with patch.object(gui_source, 'GROUPS_MAX', 1):
            self.reread()
            found = self.source(self.made['cited'])['lens']
        self.assertEqual([len(found[part]['groups']) for part in ('own', 'file')], [1, 0])
        self.assertEqual([(found[part]['sections'], found[part]['documents']) for part in ('own', 'file')],
                         [(whole[part]['sections'], whole[part]['documents']) for part in ('own', 'file')])

    def test_the_approximate_part_is_the_origin_batchs_sections_in_the_files_the_source_map_gives_the_node(self):
        # ledger.source_map: with a heading hint the Node goes to that section's file only, without one to every file of
        # the batch. The fixture's batch has one document; this one has two (and a section the index no longer has).
        sections = {'s_one': {'fileId': 'f_a'}, 's_two': {'fileId': 'f_b'}, 's_three': {'fileId': 'f_a'}}
        batch = {'sectionIds': ['s_one', 's_two', 's_three', 's_gone'], 'fileIds': ['f_a', 'f_b']}

        def approximate(best):
            origin = {'batchId': 'b_x', 'bestSectionId': best, 'score': 1 if best else 0}
            tables = SimpleNamespace(sections=sections, files={'f_a': {}, 'f_b': {}}, batches={'b_x': batch},
                                     data={'nodes': {'n_x': {'exact': [], 'approx': origin}}})
            return gui_source.source_parts(tables, 'n_x')['approximate']
        self.assertEqual(approximate('s_three'), ['s_one', 's_three'], "the hint's document only")
        self.assertEqual(approximate(None), ['s_one', 's_two', 's_three'], 'every document of the batch')

    def test_a_node_outside_the_ledger_has_an_empty_lens_and_a_node_that_is_unknown_is_not_found(self):
        lens = self.source(self.made['manual'])['lens']
        self.assertEqual((lens['own']['groups'], lens['file']['groups'], lens['approximate'], lens['batches']['total'], lens['questions']['total']),
                         ([], [], None, 0, 0))
        for asked in (lambda: gui_source.focus_source(self.ctx, 'n_nobody_here'),
                      lambda: gui_source.focus_source_group(self.ctx, 'n_nobody_here', 'own')):
            with self.assertRaisesRegex(NotFoundError, 'unknown node n_nobody_here'):
                asked()


class DocumentTests(SourceCase):
    def test_document_focus_counts_what_the_source_map_counts_in_every_section_state(self):
        data = self.source_map()
        files = {item['fileId']: item for item in data['files']}
        design = self.doc(self.file_of('DESIGN.md'))
        self.assertEqual(design['states'], files[self.file_of('DESIGN.md')]['states'])
        self.assertEqual({state for state, number in design['states'].items() if number}, set(gui_source.STATES), 'the fixture has every state')
        self.assertEqual(design['open']['total'], sum(design['states'][state] for state in OPEN))
        self.assertEqual(design['cli'], self.ctx.cli('bulk', 'map', str(self.bulk[0]), '--index', str(self.bulk[1]), '--file', self.file_of('DESIGN.md')))
        self.assertEqual(at_field(run_cli(shlex.split(design['cli'])[1:]), design['field']), design['target']['sections'])
        for file_id, item in files.items():
            found = self.doc(file_id)
            self.assertEqual((found['states'], found['target']['sections'], found['questions']['total'], found['questions']['blocking']),
                             (item['states'], item['sections'], item['questions'], item['blockingQuestions']), item['path'])
            self.assertEqual(found['batches']['total'], sum(file_id in batch['fileIds'] for batch in data['batches']))
            exact = set(item['exactNodeIds']) & set(self.made['nodes'])
            self.assertEqual((found['nodes']['exact'], found['nodes']['approximate']),
                             (len(exact), len((set(item['approxNodeIds']) - exact) & set(self.made['nodes']))), item['path'])
            for group in gui_source.DOC_GROUPS:
                rows = self.every_group_row(lambda **arguments: gui_source.focus_doc_group(self.ctx, file_id, **arguments), group=group)
                if group in LAYERS:
                    layer = next((entry for entry in found['nodes']['layers'] if entry['layer'] == group), {'total': 0})
                    self.assertEqual(len(rows), layer['total'], (item['path'], group))
                elif group in ('batches', 'questions'):
                    self.assertEqual(len(rows), found[group]['total'], (item['path'], group))
                else:
                    self.assertEqual(len(rows), found['open']['total'] if group == 'open' else item['states'][group], (item['path'], group))
        self.assertEqual(sum(entry['total'] for entry in design['nodes']['layers']), design['nodes']['total'])
        self.assertEqual((design['nodes']['exact'], design['nodes']['approximate']), (1, 1), 'n_cited through three parts, n_plain approximately')

    def test_a_document_and_a_registered_file_at_its_path_open_each_other(self):
        code = self.file_of('src/cart.ts')
        self.assertEqual(self.doc(code)['file'], {'id': self.made['file'], 'path': 'sources/src/cart.ts'})
        self.assertEqual(gui_source.focus_file_doc(self.ctx, self.made['file'])['result'],
                         {'id': self.made['file'], 'document': {'id': code, 'path': 'src/cart.ts', 'classification': self.doc(code)['target']['classification']}})
        self.assertIsNone(self.doc(self.file_of('DESIGN.md'))['file'])
        put = self.list_of(kind='documents', every='true')['rows']
        self.assertEqual({row['id']: row['file'] for row in put}[code], {'id': self.made['file']})
        with self.assertRaisesRegex(NotFoundError, 'unknown document'):
            self.doc(self.made['cited'])  # a Node ID is of the document pattern: no document has it
        with self.assertRaises(NotFoundError):
            gui_source.focus_file_doc(self.ctx, 'a_nobody_here')

    def test_the_lists_of_documents_are_the_source_maps_files(self):
        data = self.source_map()
        files = {item['fileId']: item for item in data['files']}
        every = self.every_row(kind='documents', every='true')
        self.assertEqual({row['id'] for row in every}, set(files))
        opened = self.every_row(kind='documents')
        self.assertEqual({row['id'] for row in opened}, {file_id for file_id, item in files.items() if sum(item['states'][state] for state in OPEN)})
        order = [(-row['open'], row['path'], row['id']) for row in every]
        self.assertEqual(order, sorted(order), 'documents with more open sections first, then by path')
        for row in every:
            self.assertEqual((row['states'], row['sections'], row['questions'], row['blocking']),
                             (files[row['id']]['states'], files[row['id']]['sections'], files[row['id']]['questions'], files[row['id']]['blockingQuestions']))
            self.assertEqual(row['why'], {'kind': 'indexed', 'open': row['open']})
        self.assertTrue(all(row['why'] == {'kind': 'open', 'sections': row['open']} and row['open'] > 0 for row in opened))
        home = self.home(self.bulk)['launchers'][4]
        self.assertEqual((home['number'], home['of'], home['opens'], home['ofOpens'], home['unknown']),
                         (len(opened), len(every), {'kind': 'documents'}, {'kind': 'documents', 'every': 'true'}, None))
        ledger, index = (json.loads(path.read_text(encoding='utf-8')) for path in self.bulk)
        for name in ('설계', '통계', '알림'):  # three open parts of DESIGN.md are decided: GUIDE.md has more open parts now
            ledger = decide(ledger, index, self.made['sections'][name], 'excluded', reason='not needed', actor='test')
        self.bulk[0].write_bytes(encode_json(ledger))
        self.reread()
        opened = {item['path']: sum(item['states'][state] for state in OPEN) for item in self.source_map()['files']}
        expected = sorted((path for path, number in opened.items() if number), key=lambda path: (-opened[path], path))
        self.assertNotEqual(expected, sorted(expected), 'the case: more open sections first is not the order of the paths')
        self.assertEqual([row['path'] for row in self.every_row(kind='documents')], expected)


class BatchTests(SourceCase):
    def test_batch_focus_in_every_state_is_what_bulk_status_says(self):
        data = self.source_map()
        states = {batch['batchId']: batch['state'] for batch in data['batches']}
        self.assertEqual(states, {'b_one': 'reflected', 'b_two': 'reflected', 'b_three': 'not_applied', 'b_rev': 'reverted', 'b_four': 'unlinked',
                                  'b_five': 'withdrawn', 'b_fail': 'status_failed', 'b_rules': 'reflected'}, 'the fixture has a batch in every kind of state')
        history = {item['changeSetId']: item for item in every_entry(HistoryQuery(self.project))}
        for batch in data['batches']:
            found = self.batch(batch['batchId'])
            self.assertEqual((found['target']['state'], found['target']['proposalId']), (batch['state'], batch['proposalId']))
            self.assertEqual((found['sections']['total'], found['nodes']['created'], found['questions']['total'], found['assumptions']['total']),
                             (len(batch['sectionIds']), len(batch['createdNodeIds']), sum(question['batchId'] == batch['batchId'] for question in data['questions']),
                              len(batch['assumptions'])))
            item = history.get(batch['changeSetId'])
            self.assertEqual(found['change'], {'id': batch['changeSetId'], 'executionStatus': item['executionStatus'] if item else None,
                                               'status': item['status'] if item else None, 'appliedAt': item.get('appliedAt') if item else None}
                             if batch['changeSetId'] else None, batch['batchId'])
            for group in gui_source.BATCH_PARTS:
                rows = self.every_group_row(lambda **arguments: gui_source.focus_batch_group(self.ctx, batch['batchId'], **arguments), group=group)
                self.assertEqual(len(rows), found[group]['total'])
                if group == 'nodes':
                    self.assertEqual(len(rows), len([node for node in batch['createdNodeIds'] if node in self.made['nodes']]))
        self.assertEqual(self.batch('b_fail')['change']['executionStatus'], 'not_recorded', 'a failed record no journal holds')
        self.assertEqual(self.batch('b_rev')['change']['status'], history[self.made['rev_change']]['status'])
        self.assertEqual(self.batch('b_five')['retired'], {'total': 1, 'rows': [{'proposalId': 'prop_gone', 'changeSetId': expected_change_set_id('prop_gone'),
                                                                                'executionStatus': None}]})
        self.assertTrue(self.batch('b_five')['target']['withdrawn'])
        with self.assertRaisesRegex(NotFoundError, 'unknown batch b_nobody'):
            self.batch('b_nobody')

    def test_the_command_of_batch_focus_prints_the_number_of_its_sections(self):
        # The field the screen names beside its sections is the batch's own number, read from the command's real output.
        printed = {}
        for batch in self.source_map()['batches']:
            found = self.batch(batch['batchId'])
            self.assertEqual(found['field'], f'batches[batchId={batch["batchId"]}].sections')
            if found['cli'] not in printed:
                printed[found['cli']] = run_cli(shlex.split(found['cli'])[1:])
            self.assertEqual(at_field(printed[found['cli']], found['field']), found['sections']['total'], batch['batchId'])
        self.assertEqual(len(printed), 1, 'one command, `bulk status --summary`, prints every batch')
        # The part 빼기 of b_one is deleted from its document and the ledger is moved to the rebuilt index (`inspan bulk rebase`):
        # the batch record keeps the ID, so `bulk status` still counts two sections; the screen and `bulk map` count the one left.
        design = self.app / 'sources' / 'DESIGN.md'
        design.write_text(design.read_text(encoding='utf-8').replace('\n## 빼기\n\n빼기 본문\n', ''), encoding='utf-8')
        index = inventory_index(scan_inventory(self.app / 'sources'))
        rebased = rebase_ledger(self.ledger(), json.loads(self.bulk[1].read_text(encoding='utf-8')), index, project=self.project)
        self.assertEqual(rebased['droppedSectionIds'], [self.made['sections']['빼기']])
        self.bulk[0].write_bytes(encode_json(rebased['ledger']))
        self.bulk[1].write_bytes(encode_json(index))
        self.reread()
        found = self.batch('b_one')
        self.assertEqual(found['sections']['total'], 1)
        status = run_cli(shlex.split(next(iter(printed)))[1:])
        self.assertEqual(at_field(status, 'batches[batchId=b_one].sections'), 2, 'the number bulk status prints is not the screen\'s here')
        self.assertEqual((shlex.split(found['cli'])[1:3], found['field']), (['bulk', 'map'], 'batches[batchId=b_one].sectionIds'))
        self.assertEqual(at_field(run_cli(shlex.split(found['cli'])[1:]), found['field']), 1)

    def test_the_nodes_total_of_a_batch_is_the_created_nodes_the_model_has_and_its_group_routes_total(self):
        # A Node the batch's ChangeSet created goes to the trash through Core; `created` stays the ChangeSet's,
        # `total` is what the group route lists.
        self.assertEqual(self.batch('b_one')['nodes'], {**self.batch('b_one')['nodes'], 'created': 2, 'total': 2})
        prepared = prepare_node_deletion(self.project, self.made['plain'])
        apply_changeset(self.project, prepared, {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'fixture reviewer',
                                                 'approvedAt': '2026-11-14T00:00:00Z'})
        self.reread()
        found = self.batch('b_one')['nodes']
        group = gui_source.focus_batch_group(self.ctx, 'b_one', 'nodes')['result']
        self.assertEqual((found['created'], found['total'], group['total']), (2, 1, 1))
        self.assertEqual([row['id'] for row in found['rows']], [row['id'] for row in group['rows']], 'the rows the total counts')
        self.assertNotIn(self.made['plain'], ModelQuery(self.project).nodes)

    def test_batch_focus_answers_the_ledger_when_the_history_cannot_be_read(self):
        # server-defence-1: a ledger answer; the execution states are the history's and are unknown then.
        error = HistoryError('INVALID_HISTORY', 'committed transaction is missing history or validation evidence')
        with patch.object(gui_history, 'table_of', side_effect=error):
            self.reread()
            found = self.batch('b_five')
            self.assertEqual(found['historyError'], {'code': 'INVALID_HISTORY', 'message': str(error)})
            self.assertEqual((found['retired']['rows'][0]['executionStatus'], found['target']['state']), (None, 'withdrawn'))
            found = self.batch('b_one')
            self.assertEqual(found['change'], {'id': found['change']['id'], 'executionStatus': None, 'status': None, 'appliedAt': None})
            self.assertEqual((found['sections']['total'], found['nodes']['total'], found['questions']['total']), (2, 2, 2), 'the ledger part')
            self.assertEqual(self.source(self.made['cited'])['last']['error'], {'code': 'INVALID_HISTORY', 'message': str(error)})
        self.reread()
        self.assertIsNone(self.batch('b_one')['historyError'])
        self.assertEqual(self.batch('b_one')['change']['executionStatus'], 'committed')

    def test_the_lists_of_batches_and_questions_are_the_source_maps(self):
        data = self.source_map()
        rows = self.every_row(kind='batches')
        self.assertEqual(len(rows), len(data['batches']))
        ledger = {batch['batchId']: number for number, batch in enumerate(self.ledger()['batches'])}
        revisions = {batch['batchId']: batch['revision'] for batch in self.ledger()['batches']}
        self.assertEqual([row['id'] for row in rows], sorted(ledger, key=lambda batch_id: (-revisions[batch_id], -ledger[batch_id])))
        for state in gui_source.BATCH_STATES:
            self.assertEqual([row['id'] for row in self.every_row(kind='batches', state=state)],
                             [row['id'] for row in rows if row['state'] == state], state)
        design = self.file_of('DESIGN.md')
        narrowed = self.every_row(kind='batches', document=design)
        self.assertEqual([row['id'] for row in narrowed], [row['id'] for row in rows if design in self.batch_files(data, row['id'])])
        self.assertEqual(self.list_of(kind='batches', document=design)['head']['subject'], {'kind': 'document', 'id': design, 'path': 'DESIGN.md'})
        questions = self.every_row(kind='questions')
        self.assertEqual(len(questions), len(data['questions']))
        self.assertEqual([(row['batchId'], row['id']) for row in questions if row['id'] == 'q_same'], [('b_one', 'q_same'), ('b_two', 'q_same')],
                         'one question ID in two Proposals: two rows, the blocking one first')
        self.assertEqual([row['blocking'] for row in questions], sorted((row['blocking'] for row in questions), reverse=True))
        for blocking in ('true', 'false'):
            self.assertEqual(len(self.every_row(kind='questions', blocking=blocking)),
                             sum(question['blocking'] == (blocking == 'true') for question in data['questions']), blocking)
        self.assertEqual([row['id'] for row in self.every_row(kind='questions', batch='b_two')], ['q_same'])
        self.assertEqual(self.list_of(kind='questions', batch='b_two')['head']['subject'], {'kind': 'batch', 'id': 'b_two', 'state': 'reflected'})
        with self.assertRaisesRegex(NotFoundError, 'unknown batch'):
            self.list_of(kind='questions', batch='b_nobody')
        # A later batch asks a blocking question after one that does not block: blocking first all the same.
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_four', 'status': 'ready', 'summary': 'Four',
                    'operations': [], 'questions': [{'id': 'q_later', 'text': '나중에 볼 질문', 'blocking': False},
                                                    {'id': 'q_stop', 'text': '막는 질문', 'blocking': True}]}
        self.bulk[0].write_bytes(encode_json(link_batch(self.ledger(), 'b_four', 'prop_four', proposal=proposal)))
        self.reread()
        questions = self.every_row(kind='questions')
        self.assertEqual([row['id'] for row in questions], ['q_same', 'q_stop', 'q_one', 'q_same', 'q_later'])
        self.assertEqual([row['blocking'] for row in questions], [True, True, False, False, False])
        with self.assertRaisesRegex(NotFoundError, 'unknown document'):
            self.list_of(kind='batches', document='f_0000000000000000')

    def batch_files(self, data, batch_id):
        return next(batch['fileIds'] for batch in data['batches'] if batch['batchId'] == batch_id)

    def test_every_command_a_head_of_the_ledger_or_the_history_names_prints_the_number(self):
        named = {}
        for arguments in ({'kind': 'documents'}, {'kind': 'documents', 'every': 'true'}, {'kind': 'batches'}, {'kind': 'batches', 'state': 'reflected'},
                          {'kind': 'questions'}, {'kind': 'questions', 'blocking': 'true'}, {'kind': 'questions', 'blocking': 'false'},
                          {'kind': 'questions', 'document': self.file_of('DESIGN.md')}, {'kind': 'questions', 'batch': 'b_one'},
                          {'kind': 'questions', 'batch': 'b_one', 'blocking': 'true'}, {'kind': 'questions', 'batch': 'b_one', 'blocking': 'false'},
                          {'kind': 'questions', 'batch': 'b_one', 'document': self.file_of('DESIGN.md')},
                          {'kind': 'changes'}, {'kind': 'changes', 'every': 'true'}, {'kind': 'changes', 'node': self.made['cited']}):
            found = self.list_of(**arguments)
            self.assertEqual(found['head']['cli'] is None, found['head']['field'] is None, arguments)
            if found['head']['cli']:
                named[found['head']['title']] = found
        self.assertEqual(sorted(named), sorted(['documents.every', 'batches.all', 'questions.all', 'questions.blocking', 'questions.document',
                                                'questions.batch', 'questions.blocking.batch', 'changes.every', 'changes.node']),
                         'changes.records names none: `log` lists the journal-only entry and the attempt too; nor does a batch narrowed to a '
                         'document, or to the questions that block nothing (server-truth-6: one batch alone is a row of `bulk status`)')
        self.assertEqual((named['questions.batch']['head']['field'], named['questions.blocking.batch']['head']['field']),
                         ('batches[batchId=b_one].questions', 'batches[batchId=b_one].blockingQuestions'))
        self.assertEqual((named['questions.batch']['total'], named['questions.blocking.batch']['total']), (2, 1))
        for title, found in named.items():
            words = shlex.split(found['head']['cli'])
            self.assertEqual(words[-2:], ['--project', str(self.app)], title)
            self.assertEqual(found['head']['cli'], self.ctx.cli(*words[1:-2]), 'built by the one place that makes command lines')
            self.assertEqual(at_field(run_cli(words[1:]), found['head']['field']), found['total'], title)


class LedgerStartLineTests(unittest.TestCase):
    """The no-ledger line starts this same server again: its port, folders and --read-only, run once it is stopped."""

    def test_the_start_line_keeps_this_servers_port_folders_and_read_only(self):
        store = example_copy(self)
        app = store.parent
        plain = gui_api.GuiContext(store, edit=True)
        plain.port = 8765
        self.assertEqual(shlex.split(gui_source.unavailable(plain, None)['cli']),
                         ['inspan', 'gui', '--port', '8765', '--ledger', '<ledger>', '--index', '<index>', '--project', str(app)],
                         'default folders are not named; review writes on is the default')
        given = gui_api.GuiContext(store, export_dir=app / 'out docs', work_dir=app / 'w', edit=False)
        given.port = 9000
        words = shlex.split(gui_source.unavailable(given, None)['cli'])
        self.assertEqual(words[2:11], ['--port', '9000', '--export-dir', str(app / 'out docs'), '--work-dir', str(app / 'w'),
                                       '--read-only', '--ledger', '<ledger>'])
        self.assertEqual(gui_api.GuiContext(store).gui_options(), ['--read-only'], 'a context made in code has no port')


class LedgerStateTests(SourceCase):
    def test_without_a_ledger_every_answer_says_so_and_names_the_start_line(self):
        self.bulk = None
        self.reread()
        start = self.ctx.cli('gui', *self.ctx.gui_options(), '--ledger', '<ledger>', '--index', '<index>')
        found = self.source(self.made['cited'])
        self.assertEqual(found['line'], {'state': 'no_ledger', 'batch': None, 'documents': {'total': 0, 'first': None}, 'citation': None,
                                         'change': {'id': self.made['one'], 'appliedAt': found['line']['change']['appliedAt']}, 'cli': start, 'error': None})
        self.assertEqual((found['ledger'], found['lens']), (None, None))
        self.assertEqual(found['last']['change']['id'], self.made['two'], 'the history is read without a ledger')
        for answer in (gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md')), gui_source.focus_batch(self.ctx, 'b_one'),
                       gui_source.focus_file_doc(self.ctx, self.made['file'])):
            self.assertIsNone(answer['result'])
            self.assertEqual(answer['gui']['unavailable'], {'state': 'no_ledger', 'cli': start, 'error': None})
        for asked in (lambda: gui_source.focus_doc_group(self.ctx, self.file_of('DESIGN.md'), 'open'),
                      lambda: gui_source.focus_batch_group(self.ctx, 'b_one', 'sections'),
                      lambda: gui_source.focus_source_group(self.ctx, self.made['cited'], 'own')):
            with self.assertRaisesRegex(ValueError, 'needs a server started with --ledger and --index'):
                asked()
        for kind in gui_find.LEDGER_KINDS:
            found = gui_find.find_list(self.ctx, {'kind': kind}, self.overview, None, self.bulk_cache)['result']
            self.assertEqual((found['total'], found['rows'], found['head']['unavailable']), (None, [], {'state': 'no_ledger', 'cli': start, 'error': None}))
        self.assertEqual(gui_history.focus_change(self.ctx, self.made['one'])['result']['batch'], {'state': 'no_ledger', 'id': None, 'batchState': None, 'cli': start})
        launcher = self.home()['launchers'][4]
        self.assertEqual((launcher['number'], launcher['of'], launcher['unknown']), (None, None, 'no_ledger'))

    def test_a_ledger_that_cannot_be_read_is_said_and_read_again_once_it_changes(self):
        good = self.bulk[0].read_bytes()
        for broken in (b'{not json', b'[]', b'{"batches": 5}'):
            self.bulk[0].write_bytes(broken)
            line = self.source(self.made['cited'])['line']
            self.assertEqual((line['state'], line['cli'], line['batch']), ('ledger_unreadable', None, None), broken)
            self.assertTrue(line['error']['code'] and line['error']['message'], broken)
            self.assertEqual(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))['gui']['unavailable']['state'], 'ledger_unreadable')
            self.assertEqual(self.list_of(kind='batches')['head']['unavailable']['state'], 'ledger_unreadable')
            self.assertEqual(self.home(self.bulk)['launchers'][4]['unknown'], 'ledger_unreadable')
            with self.assertRaisesRegex(ValueError, 'the ledger or the index cannot be read'):
                gui_source.focus_batch_group(self.ctx, 'b_one', 'sections')
        self.bulk[0].write_bytes(good)
        self.assertEqual(self.source(self.made['cited'])['line']['state'], 'source')
        self.bulk[1].unlink()
        self.assertEqual(self.source(self.made['cited'])['line']['state'], 'ledger_unreadable')

    def test_the_tables_are_built_once_and_again_only_after_the_model_or_the_ledger_changed(self):
        index = gui_source.source_index(self.ctx)
        built = lambda answer: not answer['gui']['cached']  # noqa: E731
        made = self.made
        with counted_maps() as computed:
            self.assertTrue(built(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))))
            for _ in range(2):
                self.assertFalse(built(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))))
                self.assertFalse(built(gui_source.focus_batch(self.ctx, 'b_one')))
                self.list_of(kind='questions')
                self.home(self.bulk)
            self.assertEqual(computed.count(), 1, 'one source map for every answer of one snapshot and one ledger')
            ledger, index_data = (json.loads(path.read_text(encoding='utf-8')) for path in self.bulk)
            self.bulk[0].write_bytes(encode_json(decide(ledger, index_data, made['sections']['통계'], 'excluded', reason='later', actor='fixture')))
            self.assertTrue(built(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))), 'the ledger changed')
            self.assertEqual(self.doc(self.file_of('DESIGN.md'))['states']['excluded'], 2)
            self.assertEqual(computed.count(), 2)
            self.commit([self.link('op_more', UX, made['plain'])], 'prop_more')
            self.assertTrue(built(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))), 'the model changed')
            self.assertFalse(built(gui_source.focus_doc(self.ctx, self.file_of('DESIGN.md'))))
            self.assertEqual(computed.count(), 3)
            self.assertEqual(computed.own.call_count, 0, "the server's BulkCache computed each: one map for every reader of the server")
        self.assertIsNotNone(index.entry)
        # The history table: once a history state, again after the history changed.
        with patch.object(gui_history, 'HistoryTable', wraps=gui_history.HistoryTable) as tables:
            self.reread()
            for _ in range(3):
                self.source(made['cited'])
                gui_history.focus_change(self.ctx, made['one'])
                self.list_of(kind='changes')
            self.assertEqual(tables.call_count, 1)
            self.commit([self.link('op_again', ARC_NODE, made['plain'])], 'prop_again')
            self.list_of(kind='changes')
            self.assertEqual(tables.call_count, 2)


    def test_one_source_map_is_computed_for_every_reader_of_one_snapshot_in_either_order(self):
        # server-defence-4: /api/overview, /api/bulk, Home, the section search and document Focus of one snapshot share one source map,
        # in the two orders a person meets first (the Overview, then Find; Find, then a search), as Home, /api/bulk and the search did
        # before P4. Each order on a fresh server.
        search = '/api/search?' + urlencode({'q': '담기', 'kind': 'section'})
        document = f'/api/focus/doc/{self.file_of("DESIGN.md")}'
        for order in (('/api/overview', '/api/bulk', '/api/home', search, document), ('/api/home', search, '/api/bulk', '/api/overview', document)):
            self.serve(bulk=self.bulk)
            with counted_maps() as computed:
                for path in order:
                    self.get(path)
                self.get(document)
                self.get(f'/api/focus/node/{self.made["cited"]}/source')
            self.assertEqual(computed.count(), 1, order)
            found = self.get(search)['result']['groups']
            self.assertGreater(next(group['total'] for group in found if group['kind'] == 'section'), 0, 'the search read the map')

ARC_NODE = 'n_arc_008'


class BoundsTests(SourceCase):
    """The answers of a ledger at Core's limits (gui_ledger_fixture): within the caps, texts cut first, counts whole."""

    def setUp(self):
        super(SourceCase, self).setUp()
        self.store = example_copy(self)
        self.made = ledger_fixture(self.store, **LIMITS)
        self.project, self.app, self.bulk = self.store, self.store.parent, self.made['bulk']
        self.reread()

    def assert_bounded(self, answer, focus=True):
        sent = gui_api.json_body(answer)
        self.assertLessEqual(len(sent), gui_focus.FOCUS_BYTES if focus else gui_find.LIST_BYTES)
        if focus:
            self.assertLessEqual(rows_of(answer['result']), 170)
        else:
            self.assertLessEqual(len(answer['result']['rows']), gui_find.PAGE)
        return answer['result']

    def test_every_answer_stays_within_its_caps_and_cuts_texts_before_rows(self):
        made = self.made
        batch = self.assert_bounded(gui_source.focus_batch(self.ctx, made['batches'][0]))
        self.assertEqual((batch['sections']['total'], batch['questions']['total'], batch['nodes']['created']), (500, 300, 600), 'counts are never cut')
        self.assertLessEqual(len(batch['sections']['groups']), gui_source.BATCH_GROUPS)
        self.assertIsNotNone(batch['cut'], 'five hundred headings of 120 Korean characters')
        self.assertIn(batch['cut']['chars'], gui_focus.CUT_CHARS)
        self.assertTrue(batch['cut']['rows'] == gui_focus.GROUP_ROWS or batch['cut']['chars'] == gui_focus.CUT_CHARS[-1],
                        'rows are cut only after the texts are at their shortest')
        for node_id in made['nodes'][:40] + made['nodes'][-1:]:
            found = self.assert_bounded(gui_source.focus_source(self.ctx, node_id))
            self.assertLessEqual(sum(len(found['lens'][part]['groups']) for part in gui_source.PARTS if found['lens'][part]), gui_source.GROUPS_MAX)
        for file_id in [item['fileId'] for item in made['index']['files']][:40]:
            self.assert_bounded(gui_source.focus_doc(self.ctx, file_id))
        change = self.assert_bounded(gui_history.focus_change(self.ctx, made['changeSet']))
        self.assertEqual(change['operations']['total'], 600)
        acted = self.assert_bounded(gui_history.focus_change(self.ctx, made['actionsChangeSet']))
        self.assertEqual((acted['operations']['total'], acted['operations']['groupsTotal'], acted['operations']['more']), (6 * 4, 4, []))
        self.assertIsNotNone(acted['cut'], 'four groups of titles of 200 Korean characters')
        self.assertIn(acted['cut']['chars'], gui_focus.CUT_CHARS)
        self.assertLessEqual(len(change['approval']['approvedBy']), gui_history.ID_CHARS)
        for kind, arguments in (('documents', {'every': 'true'}), ('documents', {}), ('batches', {}), ('questions', {}), ('changes', {})):
            found = self.assert_bounded(gui_find.find_list(self.ctx, {'kind': kind, **arguments}, self.overview, self.bulk, self.bulk_cache), focus=False)
            self.assertIsNotNone(found['total'])
        self.assertIsNotNone(self.list_of(kind='questions')['cut'], 'fifty questions of 240 characters and their long paths')
        for group in gui_source.BATCH_PARTS:
            self.assert_bounded(gui_source.focus_batch_group(self.ctx, made['batches'][0], group), focus=False)
        self.assert_bounded(gui_history.focus_change_group(self.ctx, made['changeSet'], 'node.create'), focus=False)
        for text in batch['questions']['rows'] + [{'text': text} for text in batch['assumptions']['rows']]:
            self.assertLessEqual(len(text['text']), gui_source.TEXT_CHARS)

    def test_the_first_document_of_every_source_line_is_one_the_node_cites(self):
        # A batch of hundreds of documents whose Nodes each cite one of them, one Node 30, one none (approximate).
        self.assertEqual(assert_first_documents(self, self.made['nodes']), LIMITS['nodes'])

    def test_a_node_cited_from_more_documents_than_lines_carries_twenty_groups_and_counts_them_all(self):
        # server-defence-8: the 20 document groups of the Source lens (its 20 lines); without the cap this Node's answer is
        # over FOCUS_BYTES even with every text and list cut, and the route answers 500.
        node_id = self.made['nodes'][0]
        found = self.assert_bounded(gui_source.focus_source(self.ctx, node_id))
        own = found['lens']['own']
        self.assertEqual((own['sections'], own['documents'], len(own['groups'])), (30, 30, gui_source.GROUPS_MAX))
        self.assertGreater(own['documents'], gui_source.GROUPS_MAX)
        self.assertEqual((found['lens']['file']['groups'], found['lens']['approximate']), ([], None))
        self.assertIsNotNone(found['cut'])
        page = self.assert_bounded(gui_source.focus_source_group(self.ctx, node_id, part='own'), focus=False)
        self.assertEqual((page['total'], len({row['document']['id'] for row in page['rows']})), (own['sections'], own['documents']),
                         'the group route gives every section of the part, the documents past the twentieth too')


class EmptyModelTests(HomeCase):
    def test_an_empty_model_and_a_model_without_changesets_answer_with_zero(self):
        for folder in ('nodes', 'edges'):
            for path in (self.project / 'model' / folder).glob('*.json'):
                path.unlink()
        for path in (self.project / 'changes').glob('*.json'):
            path.unlink()
        self.reread()
        home = self.home()
        self.assertEqual({launcher['key']: launcher['number'] for launcher in home['launchers']}['changes'], 0)
        found = self.list_of(kind='changes')
        self.assertEqual((found['total'], found['rows']), (len(gui_history.HistoryTable(HistoryQuery(self.project)).records), []))
        self.assertEqual(found['total'], 0)
        with self.assertRaises(NotFoundError):
            gui_source.focus_source(self.ctx, 'n_dom_002')
        with self.assertRaises(NotFoundError):
            gui_history.focus_change(self.ctx, 'chg_nobody_here')
        for kind in gui_find.LEDGER_KINDS:
            self.assertIsNone(self.list_of(kind=kind)['total'])
        self.assertEqual(self.assert_numbers_open_lists(home) > 0, True)


class RouteTests(SourceCase):
    """The nine routes over HTTP: what the functions answer, the checks every route has, hostile requests, no write."""

    def paths(self):
        made = self.made
        design = self.file_of('DESIGN.md')
        return [f'/api/focus/node/{made["cited"]}/source', f'/api/focus/node/{made["cited"]}/source/group?part=own',
                f'/api/focus/doc/{design}', f'/api/focus/doc/{design}/group?group=open', '/api/focus/batch/b_one', '/api/focus/batch/b_one/group?group=sections',
                f'/api/focus/change/{made["one"]}', f'/api/focus/change/{made["one"]}/group?group=node.create', f'/api/focus/file/{made["file"]}/doc',
                '/api/find?kind=documents', '/api/find?kind=batches', '/api/find?kind=questions', '/api/find?kind=changes']

    def test_the_routes_answer_what_the_functions_answer(self):
        self.serve(bulk=self.bulk)
        made, design = self.made, self.file_of('DESIGN.md')
        self.reread()
        for path, direct in ((f'/api/focus/node/{made["cited"]}/source', lambda: self.source(made['cited'])),
                             (f'/api/focus/doc/{design}', lambda: self.doc(design)), ('/api/focus/batch/b_rev', lambda: self.batch('b_rev')),
                             (f'/api/focus/change/{made["revert"]}', lambda: gui_history.focus_change(self.ctx, made['revert'])['result']),
                             (f'/api/focus/file/{made["file"]}/doc', lambda: gui_source.focus_file_doc(self.ctx, made['file'])['result']),
                             ('/api/find?kind=questions&blocking=true', lambda: self.list_of(kind='questions', blocking='true')),
                             (f'/api/find?kind=changes&node={made["cited"]}', lambda: self.list_of(kind='changes', node=made['cited']))):
            answer = self.get(path)
            self.assertEqual(set(answer), {'result', 'gui'})
            self.assertEqual(set(answer['gui']), {'snapshotHash', 'generation', 'cached', 'elapsedMs'}, path)
            self.assertEqual(answer['result'], direct(), path)
        self.assertEqual(self.get(f'/api/focus/doc/{design}.2', 404)['error'], {'code': 'NOT_FOUND', 'message': f'unknown document {design}.2', 'action': 'inspect', 'retryable': False},
                         'a document ID of the pattern of a split file')

    def test_hostile_requests_are_refused_and_never_reach_a_file(self):
        self.serve(bulk=self.bulk)
        made, design = self.made, self.file_of('DESIGN.md')
        long = 'n_' + 'a' * 4998
        for path in (f'/api/focus/node/{made["cited"]}/source/group', f'/api/focus/node/{made["cited"]}/source/group?part=all',
                     f'/api/focus/node/{made["cited"]}/source/group?part=own&document=..%2Fledger', f'/api/focus/node/{made["cited"]}/source/group?part=own&limit=51',
                     f'/api/focus/node/{made["cited"]}/source/group?part=OWN', f'/api/focus/node/{made["cited"]}/source/group?part=own&offset=-1',
                     f'/api/focus/doc/{design}/group', f'/api/focus/doc/{design}/group?group=L7', f'/api/focus/doc/{design}/group?group=../open',
                     '/api/focus/batch/b_one/group?group=everything', f'/api/focus/batch/b_one/group?group=nodes&document={design}',
                     '/api/focus/batch/b_one/group?group=sections&document=%2Fetc%2Fpasswd', f'/api/focus/batch/b_one/group?group=sections&document={long}',
                     f'/api/focus/change/{made["one"]}/group', f'/api/focus/change/{made["one"]}/group?group=node', f'/api/focus/change/{made["one"]}/group?group=node.erase',
                     f'/api/focus/change/{made["one"]}/group?group=attempts&limit=0',
                     '/api/find?kind=documents&every=false', '/api/find?kind=documents&every=1', '/api/find?kind=documents&state=reflected',
                     '/api/find?kind=batches&state=done', '/api/find?kind=batches&state=status_', '/api/find?kind=batches&document=..%2F..',
                     '/api/find?kind=questions&blocking=yes', '/api/find?kind=questions&batch=..%2Fb', f'/api/find?kind=questions&batch={long}',
                     '/api/find?kind=questions&every=true', '/api/find?kind=changes&every=false', f'/api/find?kind=changes&node={long}',
                     f'/api/find?kind=changes&every=true&node={made["cited"]}', '/api/find?kind=changes&node=..%2Fnodes'):
            error = self.get(path, 400)['error']
            self.assertEqual(error['code'], 'INVALID_INPUT', path)
        for path in (f'/api/focus/node/{long}/source', f'/api/focus/doc/{long}', f'/api/focus/batch/{long}', f'/api/focus/change/{long}',
                     f'/api/focus/file/{long}/doc', '/api/focus/node/..%2F..%2Fconfig/source', '/api/focus/doc/..%2Fledger', '/api/focus/doc/%2Fetc%2Fpasswd',
                     '/api/focus/batch/b%00one', '/api/focus/change/chg_one%2F..', f'/api/focus/node/{design}.2/source', '/api/focus/doc/f_ab%20cd',
                     '/api/focus/node/n_dom_002/source/', '/api/focus/doc/', '/api/focus/batches/b_one'):
            self.assertEqual(self.get(path, 404)['error']['code'], 'NOT_FOUND', path)
        for path, message in ((f'/api/focus/node/n_nobody_here/source', 'unknown node n_nobody_here'), ('/api/focus/doc/f_0000000000000000', 'unknown document f_0000000000000000'),
                              (f'/api/focus/doc/{made["cited"]}', f'unknown document {made["cited"]}'), ('/api/focus/batch/b_nobody', 'unknown batch b_nobody'),
                              ('/api/focus/change/chg_nobody_here', 'unknown ChangeSet chg_nobody_here'), ('/api/focus/batch/f_0000000000000000', 'unknown batch f_0000000000000000'),
                              ('/api/focus/file/a_nobody_here/doc', 'unknown artifact a_nobody_here')):
            self.assertEqual(self.get(path, 404)['error'], {'code': 'NOT_FOUND', 'message': message, 'action': 'inspect', 'retryable': False}, path)
        self.assertEqual(self.get(f'/api/find?kind=batches&document={design}&state=&kind=nodes')['result']['kind'], 'batches', 'a repeated field uses its first value')

    def test_host_origin_and_token_are_checked_exactly_as_on_the_other_get_routes(self):
        self.serve(bulk=self.bulk)
        reference = f'/api/nodes/{UX}'
        hostile = [{'headers': {'Host': f'evil.example:{self.port}'}}, {'token': False}, {'headers': {'X-Inspan-Token': 'wrong'}},
                   {'headers': {'Origin': 'http://evil.example'}}, {'headers': {'Origin': 'null'}}, {'headers': {'Sec-Fetch-Site': 'cross-site'}},
                   {'token': False, 'headers': {'Cookie': f'X-Inspan-Token={self.token}'}}]
        for options in hostile:
            expected = self.get(reference, 403, **options)
            for path in self.paths():
                with self.subTest(path=path, options=options):
                    self.assertEqual(self.get(path, 403, **options), expected)
        self.assertIsNone(getattr(self.server.app.ctx, 'source_index', None), 'a refused request reads nothing')
        self.assertIsNone(getattr(self.server.app.ctx, 'history_table', None))
        for path in self.paths():
            self.get(path, 200, headers={'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'})
            for method in ('POST', 'PUT', 'DELETE'):
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.get(path, 405, method=method, body={} if method == 'POST' else None)['error']['code'],
                                     'METHOD_NOT_ALLOWED')

    def test_nothing_is_written_by_any_request_but_the_history_index(self):
        self.serve(bulk=self.bulk)
        self.get('/api/project')
        self.get('/api/history')  # the history index is Core's derived cache, written by GET /api/history before this stage too
        before = tree(self.app)
        for path in self.paths():
            self.get(path)
        for node_id in self.made['nodes']:
            self.get(f'/api/focus/node/{node_id}/source')
        self.get('/api/focus/doc/f_0000000000000000', 404)
        self.get('/api/focus/batch/b_one/group?group=x', 400)
        self.assertEqual(tree(self.app), before)

    def test_the_stage_adds_nine_get_routes_and_no_route_that_writes(self):
        for edit, writes in ((False, ['/api/export']), (True, ['/api/export', '/api/review/sessions', '/api/review/defers',
                                                                 rf'/api/review/sessions/(?P<id>{gui_server.ID})/abandon',
                                                                 '/api/pending/apply', '/api/pending/reject',
                                                                 '/api/deferred/accept', '/api/deferred/rollback'])):
            self.serve(edit=edit, bulk=self.bulk)
            routes = [(method, pattern) for method, pattern, _ in self.server.app.routes()]
            self.assertEqual([pattern for method, pattern in routes if method != 'GET'], writes)
            self.assertEqual(len(routes) - len(writes), 33 + 4 + 9 + 1 + 4 + 4 + 2 + 1 + 1, 'the GET routes of P1 still served, /api/home, the four Focus routes of P3, the nine of P4, /api/open-items, the four Structure routes and its four flow routes, /api/pending and /api/pending/item, /api/nodes/{id}/list, /api/deferred')
            added = [pattern for method, pattern in routes if '/source' in pattern or '/doc' in pattern or '/batch/' in pattern or '/change/' in pattern]
            self.assertEqual(len(added), 9)
            self.assertTrue(all(gui_server.ID in pattern or gui_server.DOCUMENT_ID in pattern for pattern in added))
        self.assertEqual(gui_server.DOCUMENT_ID, gui_find.FILE_ID.pattern)


class ContractTests(SourceCase):
    """One file says what the answers of stage P4 look like, to the server and to the page: source-contract.json.

    The real routes are held to its samples here (the same fields, of the same JSON types, null where a
    sample is null, no field more); the page's tests build their stand-in answers from the same samples
    (source-contract.mjs). `PYTHONPATH=src python3 tests/test_gui_source.py --write` writes the samples
    again from the answers below: the answers of the real routes that, between them, show every case.
    """

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes, self.values = self.contract['routes'], self.contract['values']

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers = collect(self)
        self.assertEqual(sorted(self.routes), sorted(ROUTES))
        for name, route in self.routes.items():
            self.assertEqual(shape([answer for _, answer in answers[name]]), shape(route['samples'].values()),
                             f'{name}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        launchers = [launcher for _, home in answers['home'] for launcher in home['result']['launchers'] if launcher['key'] in ('documents', 'changes')]
        self.assertEqual(shape(launchers), shape(self.contract['launchers'].values()))
        whys = {kind: {row['why']['kind'] for _, answer in answers[kind] for row in answer['result']['rows']} for kind in self.values['whyKinds']}
        self.assertEqual(whys, {kind: set(found) for kind, found in self.values['whyKinds'].items()})
        titles = {answer['result']['head']['title'] for kind in ('documents', 'changes') for _, answer in answers[kind]}
        self.assertEqual(titles, set(self.values['titles']))
        lines = {layer['line'] for _, answer in answers['doc'] if answer['result'] for layer in answer['result']['nodes']['layers']}
        self.assertEqual(lines, set(self.values['lines']))
        states = {answer['result']['line']['state'] for _, answer in answers['source']}
        self.assertEqual(states, set(self.values['lineStates']), 'every state of the source line is in a sample')

    def test_the_values_and_the_arguments_are_the_servers(self):
        values = self.values
        self.assertEqual({name: values[name] for name in ('layers', 'sectionStates', 'openStates', 'batchStates', 'parts', 'docGroups', 'batchGroups',
                                                          'entities', 'actions', 'kinds', 'searchKinds', 'lineStates', 'unknown', 'citations', 'executions',
                                                          'sources', 'approvals', 'titles')},
                         {'layers': list(LAYERS), 'sectionStates': list(gui_source.STATES), 'openStates': list(gui_find.OPEN_SECTION_STATES),
                          'batchStates': list(gui_source.BATCH_STATES), 'parts': list(gui_source.PARTS), 'docGroups': list(gui_source.DOC_GROUPS),
                          'batchGroups': list(gui_source.BATCH_PARTS), 'entities': list(gui_history.ENTITIES), 'actions': list(gui_history.ACTIONS),
                          'kinds': [*gui_find.LEDGER_KINDS, gui_find.HISTORY_KIND], 'searchKinds': list(gui_search.KINDS),
                          'lineStates': ['source', 'not_from_ledger', *gui_source.UNKNOWN], 'unknown': list(gui_source.UNKNOWN),
                          'citations': ['exact', 'approximate', 'none'], 'executions': ['committed', 'rolled_back', 'not_recorded'],
                          'sources': ['changeset', 'journal', 'attempt'], 'approvals': ['pending', 'approved', 'rejected', 'not_required', 'deferred'],
                          'titles': [*gui_source.DOCUMENT_TITLES, *gui_history.CHANGE_TITLES]})
        self.assertEqual({name: values[name] for name in ('focusBytes', 'listBytes', 'page', 'groupRows', 'rowSteps', 'cutChars', 'groupsMax', 'batchGroupsMax',
                                                          'textChars', 'idChars', 'keyChars', 'pathChars', 'focusRows')},
                         {'focusBytes': gui_focus.FOCUS_BYTES, 'listBytes': gui_find.LIST_BYTES, 'page': gui_find.PAGE, 'groupRows': gui_focus.GROUP_ROWS,
                          'rowSteps': list(gui_source.ROW_STEPS), 'cutChars': list(gui_focus.CUT_CHARS), 'groupsMax': gui_source.GROUPS_MAX,
                          'batchGroupsMax': gui_source.BATCH_GROUPS, 'textChars': gui_source.TEXT_CHARS, 'idChars': gui_history.ID_CHARS,
                          'keyChars': gui_focus.KEY_CHARS, 'pathChars': gui_find.PATH_CHARS, 'focusRows': 170})
        self.assertEqual(gui_source.ROW_STEPS, gui_history.ROW_STEPS)
        self.assertEqual(values['patterns'], {'id': gui_server.ID, 'document': gui_server.DOCUMENT_ID})
        arguments = {name: route['arguments'] for name, route in self.routes.items()}
        self.assertEqual({name: arguments[name] for name in ('sourceGroup', 'docGroup', 'batchGroup', 'changeGroup')},
                         {'sourceGroup': {'accepted': list(gui_source.SOURCE_GROUP_ARGS), 'required': ['part']},
                          'docGroup': {'accepted': list(gui_source.DOC_GROUP_ARGS), 'required': ['group']},
                          'batchGroup': {'accepted': list(gui_source.BATCH_GROUP_ARGS), 'required': ['group']},
                          'changeGroup': {'accepted': list(gui_history.CHANGE_GROUP_ARGS), 'required': ['group']}})
        for kind in (*gui_find.LEDGER_KINDS, gui_find.HISTORY_KIND):
            self.assertEqual(arguments[kind], {'accepted': ['kind', *gui_find.KIND_ARGS[kind], 'offset', 'limit'], 'required': ['kind']}, kind)
            for other in set(gui_find.FIND_ARGS) - set(arguments[kind]['accepted']):
                with self.assertRaisesRegex(ValueError, f'kind {kind} does not take {other}', msg=other):
                    self.list_of(kind=kind, **{other: 'L1'})
        self.assertEqual(values['launchers'], {'documents': {'opens': {'kind': 'documents'}, 'ofOpens': {'kind': 'documents', 'every': 'true'}},
                                               'changes': {'opens': {'kind': 'changes'}, 'ofOpens': None}})
        launchers = {launcher['key']: launcher for launcher in self.home(self.bulk)['launchers']}
        for key, found in values['launchers'].items():
            self.assertEqual((launchers[key]['opens'], launchers[key]['ofOpens']), (found['opens'], found['ofOpens']), key)

    def test_the_errors_are_what_the_routes_answer(self):
        self.serve(bulk=self.bulk)
        self.assertEqual(sorted(self.contract['errors']), sorted(ERRORS))
        for name, (path, query, options, status) in ERRORS.items():
            error = self.contract['errors'][name]
            self.assertEqual((error['request'], error['status']), ({'path': path, **({'params': query} if query else {}), **({'noToken': True} if options else {})},
                                                                   status), name)
            self.assertEqual(self.get(error_path(self, path, query), status, **options), error['body'], name)
        self.assertEqual(self.contract['errors']['a kind the list does not have']['body']['error']['message'],
                         'kind must be one of: ' + ', '.join(('suggested_edges', *gui_find.KINDS)))


ROUTES = ('source', 'sourceGroup', 'doc', 'docGroup', 'batch', 'batchGroup', 'change', 'changeGroup', 'fileDoc',
          'documents', 'batches', 'questions', 'changes', 'search')


def collect(case, copy=example_copy):
    """{route: [(label, answer)]}: answers of the fixture's store, of the same store without a ledger and with one that cannot be
    read, of a ledger at Core's limits, and of an empty model, that between them show every case of every route."""
    answers = {name: [] for name in (*ROUTES, 'home')}
    made, design = case.made, case.made['files']['DESIGN.md']

    def ask(name, label, path, **arguments):
        answers[name].append((label, case.get(path + ('?' + urlencode(arguments) if arguments else ''))))

    def lists(label, **arguments):
        ask(arguments['kind'], label, '/api/find', **arguments)

    def store_answers(prefix, nodes, documents, batches, changes, ledger=True):
        ask('home', prefix, '/api/home')
        for label, node_id in nodes:
            ask('source', f'{prefix}{label}', f'/api/focus/node/{node_id}/source')
            for part in gui_source.PARTS if ledger else ():
                ask('sourceGroup', f'{prefix}{label}, part {part}', f'/api/focus/node/{node_id}/source/group', part=part)
        for label, file_id in documents:
            ask('doc', f'{prefix}{label}', f'/api/focus/doc/{file_id}')
            for group in gui_source.DOC_GROUPS:
                ask('docGroup', f'{prefix}{label}, group {group}', f'/api/focus/doc/{file_id}/group', group=group)
            lists(f'{prefix}the batches of {label}', kind='batches', document=file_id)
            lists(f'{prefix}the questions of {label}', kind='questions', document=file_id)
        for label, batch_id in batches:
            ask('batch', f'{prefix}{label}', f'/api/focus/batch/{batch_id}')
            for group in gui_source.BATCH_PARTS:
                ask('batchGroup', f'{prefix}{label}, group {group}', f'/api/focus/batch/{batch_id}/group', group=group)
            lists(f'{prefix}the questions of {label}', kind='questions', batch=batch_id)
        for label, change_id in changes:
            ask('change', f'{prefix}{label}', f'/api/focus/change/{change_id}')
            for group in ('attempts', 'warnings', 'node.create', 'edge.create', 'node.delete', 'artifact.create'):
                ask('changeGroup', f'{prefix}{label}, group {group}', f'/api/focus/change/{change_id}/group', group=group)
        for label, arguments in (('every document', {'every': 'true'}), ('the open documents', {}), ('every batch', {}), ('every question', {}),
                                 ('the blocking questions', {'blocking': 'true'}), ('the questions that block nothing', {'blocking': 'false'})):
            for kind in (('documents',) if 'document' in label else ('batches',) if 'batch' in label else ('questions',)):
                lists(f'{prefix}{label}', kind=kind, **arguments)
        for state in gui_source.BATCH_STATES[:5]:
            lists(f'{prefix}the batches {state}', kind='batches', state=state)
        for label, arguments in (('the records', {}), ('every entry', {'every': 'true'}), ('a far page', {'offset': '1000'})):
            lists(f'{prefix}{label}', kind='changes', **arguments)
        for label, node_id in nodes:
            lists(f'{prefix}the entries of {label}', kind='changes', node=node_id)
        for text in ('fixture', 'cited', '담기', '이 연결', 'chg_', 'Cited rests', '기대는 연결', 'nothing like this'):
            ask('search', f'{prefix}search {text}', '/api/search', q=text)
            ask('search', f'{prefix}search {text}, changes', '/api/search', q=text, kind='change')
            ask('search', f'{prefix}search {text}, edges', '/api/search', q=text, kind='edge')

    nodes = [('a Node of two batches', made['cited']), ('an approximate Node', made['plain']), ('a Node outside the ledger', made['manual']),
             ('a Node whose record is a journal copy', made['journaled']), ('a Node of the fixture', UX),
             ('a Node that cites the second document of its batch', made['front'])]
    documents = [('a document in every state', design), ('a document of three batches', made['files']['GUIDE.md']),
                 ('a registered code file', made['files']['src/cart.ts'])]
    batches = [(f'a batch {state}', batch_id) for batch_id, state in (('b_one', 'reflected'), ('b_three', 'not applied'), ('b_rev', 'reverted'),
                                                                      ('b_four', 'unlinked'), ('b_five', 'withdrawn'), ('b_fail', 'status failed'))]
    changes = [(label, made[name]) for label, name in (('a ChangeSet of a batch', 'one'), ('a revert', 'revert'), ('a reverted ChangeSet', 'rev_change'),
                                                        ('a rolled-back attempt', 'crash'), ('a journal-only entry', 'journal'), ('a failed record', 'failed'),
                                                        ('a ChangeSet without approval', 'auto_change'), ('a review ChangeSet', 'review'),
                                                        ('a ChangeSet that created a rejected Edge', 'rules_change'))]
    case.serve(bulk=case.bulk)
    store_answers('', nodes, documents, batches, changes)
    ask('fileDoc', 'a registered file at a document path', f'/api/focus/file/{made["file"]}/doc')
    # Without a ledger, and with one that cannot be read.
    case.serve()
    store_answers('without a ledger: ', nodes[:1], [], [], changes[:1], ledger=False)
    ask('doc', 'without a ledger', f'/api/focus/doc/{design}')
    ask('batch', 'without a ledger', '/api/focus/batch/b_one')
    ask('fileDoc', 'without a ledger', f'/api/focus/file/{made["file"]}/doc')
    case.serve(bulk=case.bulk)
    good = case.bulk[0].read_bytes()
    case.bulk[0].write_bytes(b'{not json')
    ask('source', 'a ledger that cannot be read', f'/api/focus/node/{made["cited"]}/source')
    ask('doc', 'a ledger that cannot be read', f'/api/focus/doc/{design}')
    lists('a ledger that cannot be read', kind='documents')
    ask('home', 'a ledger that cannot be read', '/api/home')
    case.bulk[0].write_bytes(good)
    # A history Core refuses to read: the ledger's answers are made all the same and say so.
    with patch.object(gui_history, 'table_of', side_effect=HistoryError('INVALID_HISTORY', 'committed transaction is missing history or validation evidence')):
        ask('source', 'a history that cannot be read', f'/api/focus/node/{made["cited"]}/source')
        ask('batch', 'a history that cannot be read', '/api/focus/batch/b_one')
    # A ledger at Core's limits: every answer cuts its texts, some cut rows; a Node cited from more documents than the lens has
    # lines, a document of many Nodes, an approximate Node with a best section, a ChangeSet of four operation groups.
    store = copy(case)
    wide = ledger_fixture(store, **LIMITS)
    case.project, case.app = store, store.parent
    case.serve(bulk=wide['bulk'])
    first = [item['fileId'] for item in wide['index']['files']][0]
    store_answers('a ledger at the limits: ', [('a Node cited from 30 documents', wide['nodes'][0]), ('an approximate Node with a best section', wide['nodes'][-1])],
                  [('a document of long names', first)], [('a batch of 500 sections', wide['batches'][0])],
                  [('a ChangeSet of 600 operations', wide['changeSet'])])
    home = next(section['fileId'] for section in wide['index']['sections'] if section['id'] == wide['ledger']['batches'][0]['sectionIds'][0])
    ask('sourceGroup', 'a ledger at the limits: a Node cited from 30 documents, part own, one document',
        f'/api/focus/node/{wide["nodes"][0]}/source/group', part='own', document=home)
    with patch.object(gui_history, 'GROUPS_MAX', 2):  # the real route under a smaller cap: four groups, two carried
        ask('change', 'a ledger at the limits: a ChangeSet of more operation groups than lines (two here)', f'/api/focus/change/{wide["actionsChangeSet"]}')
    # An empty model.
    empty = copy(case)
    for folder in ('nodes', 'edges'):
        for path in (empty / 'model' / folder).glob('*.json'):
            path.unlink()
    for path in (empty / 'changes').glob('*.json'):
        path.unlink()
    case.project, case.app = empty, empty.parent
    case.serve()
    ask('home', 'an empty model', '/api/home')
    lists('an empty model', kind='changes')
    lists('an empty model', kind='documents')
    ask('search', 'an empty model', '/api/search', q='fixture')
    return answers


def normal(answers, folders):
    """The answers as samples: the temporary folders of the test's stores are `/work/app`, and the times of `gui` are 0."""
    text = json.dumps(answers, ensure_ascii=False)
    names = {str(Path(found).resolve()) for found in folders} | {str(found) for found in folders}
    for folder in sorted(names, key=len, reverse=True):
        text = text.replace(json.dumps(folder, ensure_ascii=False)[1:-1], '/work/app')
    found = json.loads(text)
    for answer in (answer for route in found.values() for _, answer in route):
        if isinstance(answer.get('gui'), dict) and 'elapsedMs' in answer['gui']:
            answer['gui']['elapsedMs'] = 0.0
    return found


def chosen(answers, kept=()):
    """{label: answer} of the fewest answers, taken in their order, that show every case of all of them (the same `shape`), and the
    answers labelled `kept`: cases of a value the shape does not tell apart, which the page's tests draw."""
    whole = shape([answer for _, answer in answers])
    picked = []
    for label, answer in answers:
        before = shape([found for _, found in picked])
        if before == whole:
            break
        if not picked or shape([found for _, found in picked] + [answer]) != before:
            picked.append((label, answer))
    found = dict(picked)
    for label, answer in answers:
        if label in kept:
            found.setdefault(label, answer)
    return found


# Samples kept whatever their shape: a Node whose first document is not its batch's first path,
# and a rejected Edge in the search's Edge group and among the targets of the ChangeSet that created it.
KEPT = {'source': ('a Node that cites the second document of its batch',), 'change': ('a ChangeSet that created a rejected Edge',),
        'search': ('search 기대는 연결, edges',)}


ERRORS = {  # name: (path, query, options, status); `{node}`, `{change}` and `{file}` are IDs of the fixture's store
    'a Node the model does not have': ('/api/focus/node/n_nobody_here/source', {}, {}, 404),
    'a document the ledger does not have': ('/api/focus/doc/f_0000000000000000', {}, {}, 404),
    'a Node ID given as a document ID': ('/api/focus/doc/{node}', {}, {}, 404),
    'a document ID given to a Node route': ('/api/focus/node/f_0000000000000000.2/source', {}, {}, 404),
    'a batch the ledger does not have': ('/api/focus/batch/b_nobody', {}, {}, 404),
    'a ChangeSet the history does not have': ('/api/focus/change/chg_nobody_here', {}, {}, 404),
    'a file the model does not have': ('/api/focus/file/a_nobody_here/doc', {}, {}, 404),
    'a part the Source lens does not have': ('/api/focus/node/{node}/source/group', {'part': 'all'}, {}, 400),
    'a group route asked without its group': ('/api/focus/batch/b_one/group', {}, {}, 400),
    'a group document Focus does not have': ('/api/focus/doc/f_0000000000000000/group', {'group': 'L7'}, {}, 400),
    'a document given to a group of batch Focus other than sections': ('/api/focus/batch/b_one/group', {'group': 'nodes', 'document': 'f_0000000000000000'}, {}, 400),
    'a group ChangeSet Focus does not have': ('/api/focus/change/{change}/group', {'group': 'node.erase'}, {}, 400),
    'a limit over the page': ('/api/focus/node/{node}/source/group', {'part': 'own', 'limit': '51'}, {}, 400),
    'a kind the list does not have': ('/api/find', {'kind': 'everything'}, {}, 400),
    'a batch state outside its list': ('/api/find', {'kind': 'batches', 'state': 'done'}, {}, 400),
    'a value of blocking outside its list': ('/api/find', {'kind': 'questions', 'blocking': 'yes'}, {}, 400),
    'every and node given together': ('/api/find', {'kind': 'changes', 'every': 'true', 'node': '{node}'}, {}, 400),
    'an argument the list does not take': ('/api/find', {'kind': 'documents', 'state': 'reflected'}, {}, 400),
    'a batch the questions are narrowed to that the ledger does not have': ('/api/find', {'kind': 'questions', 'batch': 'b_nobody'}, {}, 404),
    'a request without the token': ('/api/focus/batch/b_one', {}, {'token': False}, 403),
}


def error_path(case, path, query):
    found = path.replace('{node}', case.made['cited']).replace('{change}', case.made['one']).replace('{file}', case.made['file'])
    query = {name: value.replace('{node}', case.made['cited']) for name, value in query.items()}
    return found + ('?' + urlencode(query) if query else '')


def write():
    """Write the samples, the errors and the launchers of source-contract.json from the answers of the real routes; keep the rest."""
    folders = []

    def copy(owner):
        store = example_copy(owner)
        folders.append(store.parent)
        return store
    case = ContractTests('test_the_real_routes_answer_in_the_shape_of_the_samples')
    SourceCase.setUp(case)
    try:
        folders.append(case.app)
        case.serve(bulk=case.bulk)
        errors = {name: {'request': {'path': path, **({'params': query} if query else {}), **({'noToken': True} if options else {})}, 'status': status,
                         'body': case.get(error_path(case, path, query), status, **options)} for name, (path, query, options, status) in ERRORS.items()}
        answers = normal(collect(case, copy), folders)
    finally:
        case.doCleanups()
    contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
    for name in ROUTES:
        contract['routes'][name]['samples'] = chosen(answers[name], KEPT.get(name, ()))
    launchers = {}
    for label, home in answers['home']:
        for launcher in home['result']['launchers']:
            if launcher['key'] in ('documents', 'changes'):
                launchers.setdefault(f'{launcher["key"]}: {label.rstrip(": ") or "a store with a ledger"}', launcher)
    contract['launchers'], contract['errors'] = launchers, errors
    CONTRACT.write_text(json.dumps(contract, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        write()
    else:
        import unittest
        unittest.main()
