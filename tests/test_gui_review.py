"""Review queue, read side: GET /api/find?kind=suggested_edges, /api/review/summary and /api/review/edges/{id}.

The queue lists suggested Edges in one fixed priority order, 50 rows a page; a row's impact gain is what
Core's own impact search adds when that Edge alone is turned confirmed; the summary says whether a batch
could be prepared; the evidence route finds the ChangeSet that created an Edge. Nothing is written.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import contextlib
import http.client
import io
import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from http_support import CoalescedHTTPConnection
from project_support import minimal_project
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.gui import review as gui_review
from inspan.gui import server as gui_server
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.query import BrokenRecordError, ModelQuery, NotFoundError, bundled_schema
from inspan.gui.server import make_server
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import CompileError, compile_proposal

DOM, PRD, UX, ARC, FEAT = 'n_dom_002', 'n_prd_003', 'n_ux_005', 'n_arc_008', 'n_feat_012'  # L1, L2, L3, L4, L6
LAYER_ORDER = ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6']
ROW_KEYS = {'id', 'revision', 'type', 'status', 'from', 'to', 'reason', 'reasonTruncated', 'gain', 'fillsEmpty', 'closesCycle',
            'reverse', 'reverseOthers', 'hub', 'hubGain', 'hubRows', 'lane', 'why'}
NODE_KEYS = {'id', 'key', 'title', 'layer', 'type', 'lifecycle'}
CONTRACT = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/review-contract.json'


class ReviewCase(unittest.TestCase):
    """A copy of tests/fixtures/minimal (five Nodes DOM < PRD < UX < ARC < FEAT, four confirmed Edges) to add records to.

    Records are written as files, the way the fixture's own are; `commit` goes through Core when a test needs
    the ChangeSet that created an Edge.
    """

    def setUp(self):
        self.project = minimal_project(self).resolve()
        self.app = self.project.parent
        self.ctx = gui_api.GuiContext(self.project)
        self.keys = 100

    def node(self, node_id, layer, title=None, **fields):
        self.keys += 1
        document = {'schemaVersion': '0.0.1', 'id': node_id, 'key': f'GEN-{self.keys}', 'layer': layer, 'type': 'note',
                    'title': title or f'Node {node_id}', 'revision': 1, 'lifecycle': 'draft',
                    'content': {'description': f'About {node_id}'}, **fields}
        (self.project / f'model/nodes/{node_id}.json').write_bytes(encode_json(document))
        return node_id

    def edge(self, edge_id, source, target, type='depends_on', status='suggested', reason=None, file=None, revision=1):
        document = {'schemaVersion': '0.0.1', 'id': edge_id, 'revision': revision, 'from': source, 'to': target,
                    'type': type, 'status': status, 'origin': 'ai', 'reason': reason or f'{source} to {target}'}
        (self.project / f'model/edges/{file or edge_id}.json').write_bytes(encode_json(document))
        return edge_id

    def dependents(self, node_id, count):
        """`count` L6 Nodes that depend on `node_id` by a confirmed Edge: its impact grows by that many."""
        for number in range(count):
            name = f'{node_id[2:]}_{number}'
            self.edge(f'e_dep_{name}', self.node(f'n_dep_{name}', 'L6'), node_id, status='confirmed')

    def commit(self, operations, proposal_id, summary='Review fixture'):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
                    'summary': summary, 'operations': operations, 'questions': []}
        change, meta = compile_proposal(proposal, self.project)
        prepared = prepare_apply(self.project, change)
        apply_changeset(self.project, prepared, {'status': 'approved', 'requestHash': prepared['requestHash'],
                                                 'approvedBy': 'test-human', 'approvedAt': '2026-11-10T00:00:00Z'})
        return change, meta

    def reread(self):
        """A context that has read nothing yet, as a server started on the files as they are now."""
        self.ctx = gui_api.GuiContext(self.project)
        return self.ctx

    def find(self, **arguments):
        return gui_review.find_payload(self.ctx, 'suggested_edges', **arguments)['result']

    def ids(self, **arguments):
        return [row['id'] for row in self.find(**arguments)['items']]

    def summary(self):
        return gui_review.summary_payload(self.ctx)['result']

    def evidence(self, edge_id, bulk=None):
        return gui_review.edge_payload(self.ctx, edge_id, bulk)

    def link(self, op_id, source, target, type='depends_on', refs=None):
        """A link_nodes operation that Core compiles to a suggested Edge (`basis: inferred`)."""
        op = {'opId': op_id, 'action': 'link_nodes', 'basis': 'inferred', 'reason': f'{source} needs {target}',
              'from': source, 'to': target, 'type': type}
        if refs is not None:
            op['sourceRefs'] = refs
        return op

    def edge_id(self, source, target, type='depends_on'):
        return next(edge['id'] for edge in ModelQuery(self.project).edges.values()
                    if (edge['from'], edge['to'], edge['type']) == (source, target, type))

    def sources(self):
        """(ledger path, index path): a folder below the application with a document and a code file, its scan
        index, and a ledger whose batch b_one holds the document's `Rules` part (the one heading with an anchor) and
        made Proposal prop_review_evidence."""
        from inspan.intake.ledger import ledger_init, link_batch, make_batch
        from inspan.code.scanner import inventory_index, scan_inventory
        folder = self.app / 'sources'
        (folder / 'src').mkdir(parents=True)
        (folder / 'src' / 'cart.ts').write_text('export function addItem() {}\n' + '// filler\n' * 30, encoding='utf-8', newline='\n')
        (folder / 'NOTES.md').write_text('# Notes\n\nintro\n\n## <a id="rules"></a>Rules\n\nrule text\n\n## Other\n\nother text\n',
                                         encoding='utf-8', newline='\n')
        index = inventory_index(scan_inventory(folder))
        section = lambda path, heading: next(s for s in index['sections']  # noqa: E731
                                             if s['path'] == path and s['headingPath'][-1:] == heading)
        self.rules, self.code = section('NOTES.md', ['Rules']), section('src/cart.ts', [])
        ledger = ledger_init(index, self.project, no_skeleton=True)
        ledger, _ = make_batch(ledger, index, section_ids=[self.rules['id']], batch_id='b_one')
        ledger = link_batch(ledger, 'b_one', 'prop_review_evidence')
        work = self.app / 'work'
        work.mkdir()
        self.ledger_path, self.index_path = work / 'ledger.json', work / 'index.json'
        self.ledger_path.write_bytes(encode_json(ledger))
        self.index_path.write_bytes(encode_json(index))
        return (self.ledger_path, self.index_path)

    def cited_model(self):
        """(bulk, refs, Artifact ID, cited Edge, plain Edge): one ChangeSet of batch b_one that registers the code file
        and links two Edges, one operation citing its sources and one citing nothing."""
        bulk = self.sources()
        artifact = {'opId': 'op_file', 'action': 'create_artifact', 'basis': 'user_explicit', 'reason': 'Register the cart',
                    'tempId': 'tmp:file',
                    'artifact': {'path': 'sources/src/cart.ts',
                                 'units': [{'tempId': 'tmp:add', 'kind': 'api', 'name': 'addItem'},
                                           {'tempId': 'tmp:drop', 'kind': 'api', 'name': 'removeItem'}],
                                 'bindings': [{'nodeId': PRD, 'relation': 'implements', 'status': 'confirmed',
                                               'reason': 'Implements the requirement'}]}}
        refs = [f'{self.rules["id"]} the rule', 'scan:' + self.code['fileId'], 'scan:inventory', 'spoken in a meeting']
        _, meta = self.commit([artifact, self.link('op_cited', UX, PRD, refs=refs), self.link('op_plain', ARC, PRD)],
                              'prop_review_evidence')
        self.reread()
        return bulk, refs, meta['temporaryIds']['tmp:file'], self.edge_id(UX, PRD), self.edge_id(ARC, PRD)

    def serve(self, bulk=None, edit=False, work_dir=None):
        """A server made in code: without `edit` (make_server's own default) it has no review write."""
        self.server = make_server(self.project, 0, bulk=bulk, edit=edit, work_dir=work_dir)
        self.port, self.token = self.server.server_address[1], self.server.app.token
        # Keep fixture teardown from waiting for the production server's 0.5s poll.
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def start(self, *options):
        """Serve as `inspan gui --project <this project> --no-browser <options>` does.

        The command parses its options and hands them to serve(), which here runs the server in a thread
        instead of in the foreground; the mode (`edit`) and the work folder are the ones the command line gives.
        """
        handed = []

        def serve(project, port, open_browser, export_dir, *, bulk, edit, work_dir, bulk_auto=False):
            handed.append(edit)
            self.serve(bulk=bulk, edit=edit, work_dir=work_dir)
            return {'status': 'stopped'}

        with patch.object(gui_server, 'serve', serve), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['gui', '--project', str(self.project), '--no-browser', *options]), 0)
        self.assertEqual(handed, [self.server.app.ctx.edit], options)

    def request(self, path, method='GET', token=True, headers=None, body=None):
        """(status, bytes). `body` is sent as JSON; bytes are sent as they are (the caller names their type)."""
        connection = CoalescedHTTPConnection('127.0.0.1', self.port, timeout=30)
        self.addCleanup(connection.close)
        sent = {'Host': f'127.0.0.1:{self.port}', **({'X-Inspan-Token': self.token} if token else {})}
        if body is not None and not isinstance(body, bytes):
            sent['Content-Type'] = 'application/json'
            body = json.dumps(body).encode('utf-8')
        sent.update(headers or {})
        connection.request(method, path, body=body, headers=sent)
        response = connection.getresponse()
        return response.status, response.read()

    def get(self, path, status=200, **options):
        found, data = self.request(path, **options)
        self.assertEqual(found, status, (path, data[:300]))
        return json.loads(data)

    def post(self, path, body, status=200, **options):
        return self.get(path, status, method='POST', body=body, **options)


def impact_set(query, node_id, edges=None):
    return {item['nodeId'] for item in query.impact(node_id, edges=edges)}


def gain_by_definition(project, edge_id):
    """(gain, impact(to) now) straight from Core: impact(to) with this Edge alone confirmed, minus impact(to) now."""
    query = ModelQuery(project)
    edge = query.get_edge(edge_id)
    now = impact_set(query, edge['to'])
    turned = [{**item, 'status': 'confirmed'} if item['id'] == edge_id else item for item in query.edges.values()]
    return len(impact_set(query, edge['to'], turned) - now), now


def priority_fixture(case):
    """A model in which each of the seven sort keys decides at least once (see QueueOrderTests.EXPECTED).

    Hubs of lane L3-L1-depends_on: n_hub_b already has two confirmed dependents, n_hub_a and n_hub_c none.
    Edge e_x03 lies in a file named to be read before e_x02, so the model's own order is not the Edge ID order,
    and e_x02 in one read after e_x08, so the largest gain of hub n_hub_b is not the one read last.
    """
    for node_id, layer in (('n_hub_z', 'L0'), ('n_hub_a', 'L1'), ('n_hub_b', 'L1'), ('n_hub_c', 'L1'), ('n_two', 'L2'),
                           ('n_src_0', 'L3'), ('n_src_1', 'L3'), ('n_src_3', 'L3'), ('n_src_4', 'L3'), ('n_src_5', 'L3'),
                           ('n_src_c', 'L3'), ('n_six', 'L6')):
        case.node(node_id, layer)
    case.dependents('n_src_5', 4)
    case.dependents('n_src_3', 2)
    case.dependents('n_src_4', 2)
    case.edge('e_imp_0', 'n_src_0', 'n_hub_b', type='implements', status='confirmed')
    case.edge('e_imp_1', 'n_src_1', 'n_hub_b', type='implements', status='confirmed')
    case.edge('e_z01', 'n_six', 'n_hub_z', reason='긴 근거 ' * 60)  # 300 characters
    case.edge('e_i01', 'n_two', 'n_hub_a', type='implements')
    case.edge('e_c01', 'n_src_c', 'n_hub_a', type='constrained_by')
    case.edge('e_x08', 'n_src_5', 'n_hub_b')
    case.edge('e_x02', 'n_src_1', 'n_hub_b', file='e_x99_holds_x02')
    case.edge('e_x03', 'n_src_0', 'n_hub_b', file='e_x00_holds_x03')
    case.edge('e_x09', 'n_src_3', 'n_hub_a')
    case.edge('e_x00', 'n_src_4', 'n_hub_c')
    case.edge('e_b01', DOM, PRD)  # the reverse of the fixture's confirmed e_001 (PRD depends on DOM)
    case.edge('e_w01', 'n_hub_a', 'n_src_3', type='constrained_by')  # the reverse of e_x09 and of e_r02
    case.edge('e_j02', PRD, UX)  # the reverse of the rejected e_j01
    case.edge('e_r01', 'n_src_0', 'n_hub_z', type='related_to')
    case.edge('e_r02', 'n_src_3', 'n_hub_a', type='related_to')
    case.edge('e_j00', 'n_six', 'n_hub_a', status='rejected')
    case.edge('e_j01', UX, PRD, status='rejected')


class QueueOrderTests(ReviewCase):
    EXPECTED = ['e_z01',  # to L0 before every to L1, though it comes from L6 (key 2 before key 3)
                'e_i01',  # from L2 before from L3, though `implements` sorts after the types below (key 3 before key 4)
                'e_c01',  # constrained_by before depends_on, though its gain is the smallest of the lane pair (key 4 before 5)
                'e_x08', 'e_x02', 'e_x03',  # hub n_hub_b first: its largest gain is 5 (key 5); 5 before 0 (key 6); x02 < x03 (key 7)
                'e_x09',  # hub n_hub_a (largest gain 3) after n_hub_b's rows with gain 0 (key 5 before key 6)
                'e_x00',  # hub n_hub_c also 3: n_hub_a < n_hub_c by Node ID, though e_x00 < e_x09 (key 5, second half)
                'e_b01', 'e_w01', 'e_j02',  # to L2, then to L3 from L1 and from L2
                'e_r01', 'e_r02']  # related_to last, though e_r01 goes to L0 (key 1)
    GAINS = {'e_z01': 1, 'e_i01': 1, 'e_c01': 1, 'e_x08': 5, 'e_x02': 0, 'e_x03': 0, 'e_x09': 3, 'e_x00': 3, 'e_b01': 3,
             'e_w01': 1, 'e_j02': 2, 'e_r01': 0, 'e_r02': 0}

    def setUp(self):
        super().setUp()
        priority_fixture(self)

    def sort_key(self, row, skip=None):
        """The seven keys computed in the test from Core reads; `skip` leaves one out (to prove that key decides)."""
        query = ModelQuery(self.project)
        edge = query.get_edge(row['id'])
        source, target = query.get_node(edge['from'])['layer'], query.get_node(edge['to'])['layer']
        same_group = [other for other in self.rows if other['status'] == row['status'] and other['lane'] == row['lane']
                      and other['hub'] == row['hub']]
        hub_gain = max(gain_by_definition(self.project, other['id'])[0] for other in same_group)
        keys = [edge['type'] == 'related_to', LAYER_ORDER.index(target), LAYER_ORDER.index(source), edge['type'],
                -hub_gain, edge['to'], -gain_by_definition(self.project, edge['id'])[0], edge['id']]
        names = ['related', 'to_layer', 'from_layer', 'type', 'hub_gain', 'hub_id', 'gain', 'edge_id']
        return tuple(key for name, key in zip(names, keys) if name != skip)

    def test_the_order_follows_the_seven_sort_keys_and_every_key_decides(self):
        result = self.find()
        self.rows = result['items']
        self.assertEqual([row['id'] for row in self.rows], self.EXPECTED)
        self.assertEqual((result['total'], result['limit'], result['offset'], result['view'], result['kind']),
                         (13, 50, 0, 'queue', 'suggested_edges'))
        # The model itself holds e_x03 before e_x02, so the Edge ID key is what puts them in order.
        stored = list(ModelQuery(self.project).edges)
        self.assertLess(stored.index('e_x03'), stored.index('e_x02'))
        # The same order from the keys computed here; without any one key this fixture comes out differently.
        by_stored_order = sorted(self.rows, key=lambda row: stored.index(row['id']))
        self.assertEqual([row['id'] for row in sorted(by_stored_order, key=self.sort_key)], self.EXPECTED)
        for name in ('related', 'to_layer', 'from_layer', 'type', 'hub_gain', 'hub_id', 'gain', 'edge_id'):
            without = [row['id'] for row in sorted(by_stored_order, key=lambda row: self.sort_key(row, skip=name))]
            self.assertNotEqual(without, self.EXPECTED, f'the fixture does not need the {name} key')

    def test_the_same_snapshot_gives_the_same_order_again(self):
        first = self.find()['items']
        self.assertEqual(self.find()['items'], first)
        self.assertEqual(gui_review.find_payload(self.reread(), 'suggested_edges')['result']['items'], first)

    def test_rows_of_one_hub_are_adjacent_inside_their_lane(self):
        rows = self.find()['items']
        groups = [(row['lane'], row['hub']) for row in rows]
        runs = [group for at, group in enumerate(groups) if at == 0 or groups[at - 1] != group]
        self.assertEqual(len(runs), len(set(runs)), 'a (lane, hub) group is split')
        lanes = [row['lane'] for row in rows]
        lane_runs = [lane for at, lane in enumerate(lanes) if at == 0 or lanes[at - 1] != lane]
        self.assertEqual(len(lane_runs), len(set(lane_runs)), 'a lane is split')
        by_id = {row['id']: row for row in rows}
        self.assertEqual({edge_id: by_id[edge_id]['hubRows'] for edge_id in ('e_x08', 'e_x02', 'e_x03', 'e_x09')},
                         {'e_x08': 3, 'e_x02': 3, 'e_x03': 3, 'e_x09': 1})
        self.assertEqual({edge_id: by_id[edge_id]['hubGain'] for edge_id in ('e_x08', 'e_x02', 'e_x09', 'e_x00', 'e_r01')},
                         {'e_x08': 5, 'e_x02': 5, 'e_x09': 3, 'e_x00': 3, 'e_r01': 0})

    def test_a_row_carries_its_gain_by_the_definition_and_its_flags(self):
        rows = {row['id']: row for row in self.find()['items']}
        self.assertEqual({edge_id: row['gain'] for edge_id, row in rows.items()}, self.GAINS)
        for edge_id, row in rows.items():
            gain, now = gain_by_definition(self.project, edge_id)
            self.assertEqual(row['gain'], gain, edge_id)
            self.assertEqual(row['fillsEmpty'], gain > 0 and not now, edge_id)
        # Another wording of the same number: `from` and what `from` reaches, less what `to` reaches already.
        query = ModelQuery(self.project)
        for edge_id in ('e_x08', 'e_x09', 'e_j02'):
            edge = query.get_edge(edge_id)
            reached = ({edge['from']} | impact_set(query, edge['from'])) - impact_set(query, edge['to']) - {edge['to']}
            self.assertEqual(rows[edge_id]['gain'], len(reached), edge_id)
        self.assertEqual({edge_id for edge_id, row in rows.items() if row['fillsEmpty']},
                         {'e_z01', 'e_i01', 'e_c01', 'e_x09', 'e_x00', 'e_j02'})
        # A related_to Edge to a Node nothing reaches yet fills nothing: confirming it changes no impact.
        self.assertEqual((rows['e_r01']['gain'], rows['e_r01']['fillsEmpty']), (0, False))
        self.assertEqual(impact_set(query, 'n_hub_z'), set())
        # e_b01 would close a cycle with the confirmed e_001: its own `to` Node is never counted.
        self.assertEqual(rows['e_b01']['gain'], 3)

    def test_a_row_has_every_field_of_the_contract(self):
        rows = {row['id']: row for row in self.find()['items']}
        row = rows['e_z01']
        self.assertEqual(set(row), ROW_KEYS)
        self.assertEqual((set(row['from']), set(row['to'])), (NODE_KEYS | {'standing'}, NODE_KEYS | {'standing'}))
        node = ModelQuery(self.project).get_node('n_six')
        self.assertEqual(row['from'], {**{key: node[key] for key in NODE_KEYS}, 'standing': 'draft'})
        self.assertEqual((row['revision'], row['type'], row['status'], row['hub'], row['lane']),
                         (1, 'depends_on', 'suggested', 'n_hub_z', 'L6-L0-depends_on'))
        whole = ModelQuery(self.project).get_edge('e_z01')['reason']
        self.assertEqual((len(whole), row['reason'], row['reasonTruncated']), (300, whole[:240], True))
        self.assertEqual((rows['e_i01']['reason'], rows['e_i01']['reasonTruncated']), ('n_two to n_hub_a', False))
        self.assertEqual({edge_id: row['why'] for edge_id, row in rows.items() if edge_id in ('e_x08', 'e_x02', 'e_r01')},
                         {'e_x08': ['propagates', 'hub_gain', 'gain'], 'e_x02': ['propagates', 'hub_gain'],
                          'e_r01': ['related_last']})

    def test_a_row_carries_the_revision_of_its_edge_and_the_evidence_those_of_its_nodes(self):
        # A draft keeps the revision it saw; a constant here would make every draft look current.
        self.edge('e_rev', self.node('n_rev_from', 'L5', revision=4), self.node('n_rev_to', 'L4', revision=2), revision=3)
        rows = {row['id']: row['revision'] for row in self.find()['items']}
        self.assertEqual((rows['e_rev'], rows['e_z01']), (3, 1))
        edge = self.evidence('e_rev')['result']['edge']
        self.assertEqual((edge['revision'], edge['from']['revision'], edge['to']['revision']), (3, 4, 2))

    def test_a_reason_is_marked_as_cut_only_when_it_is_longer_than_the_row_carries(self):
        self.edge('e_240', 'n_src_0', 'n_hub_z', reason='가' * 240)
        self.edge('e_241', 'n_src_1', 'n_hub_z', reason='가' * 241)
        rows = {row['id']: row for row in self.find()['items']}
        self.assertEqual((rows['e_240']['reason'], rows['e_240']['reasonTruncated']), ('가' * 240, False))
        self.assertEqual((rows['e_241']['reason'], rows['e_241']['reasonTruncated']), ('가' * 240, True))

    def test_reverse_pair_rows_carry_each_other(self):
        queue = {row['id']: row for row in self.find()['items']}
        rejected = {row['id']: row for row in self.find(view='rejected')['items']}
        # One suggested Edge each way, both carrying impact: each names the other, and both confirmed would be a cycle.
        self.assertEqual(queue['e_x09']['reverse'], {'id': 'e_w01', 'type': 'constrained_by', 'status': 'suggested', 'cycle': True})
        self.assertEqual(queue['e_x09']['reverseOthers'], [])
        # e_w01 has two Edges coming back: the one that would close a cycle first, the related_to one after it.
        self.assertEqual(queue['e_w01']['reverse'], {'id': 'e_x09', 'type': 'depends_on', 'status': 'suggested', 'cycle': True})
        self.assertEqual(queue['e_w01']['reverseOthers'], [{'id': 'e_r02', 'type': 'related_to', 'status': 'suggested', 'cycle': False}])
        self.assertEqual(queue['e_r02']['reverse'], {'id': 'e_w01', 'type': 'constrained_by', 'status': 'suggested', 'cycle': False})
        # The other Edge may be confirmed already, or rejected (it is then a row of the rejected view, naming this one).
        self.assertEqual(queue['e_b01']['reverse'], {'id': 'e_001', 'type': 'depends_on', 'status': 'confirmed', 'cycle': True})
        self.assertEqual(queue['e_j02']['reverse'], {'id': 'e_j01', 'type': 'depends_on', 'status': 'rejected', 'cycle': True})
        self.assertEqual(rejected['e_j01']['reverse'], {'id': 'e_j02', 'type': 'depends_on', 'status': 'suggested', 'cycle': True})
        # Edges the same way between the same Nodes are not a reverse pair; most rows have none.
        self.assertIsNone(queue['e_x08']['reverse'])
        self.assertEqual(sorted(edge_id for edge_id, row in queue.items() if row['reverse']),
                         ['e_b01', 'e_j02', 'e_r02', 'e_w01', 'e_x09'])

    def test_views_list_by_status_and_the_two_views_of_the_work_folder_are_empty_without_records(self):
        query = ModelQuery(self.project)
        queue, rejected = self.find(), self.find(view='rejected')
        self.assertEqual({row['status'] for row in queue['items']}, {'suggested'})
        self.assertEqual({row['id'] for row in queue['items']}, {edge['id'] for edge in query.get_edges(status='suggested')})
        # The rejected view: only rejected Edges, in the same order rules (to L1 before to L2).
        self.assertEqual([row['id'] for row in rejected['items']], ['e_j00', 'e_j01'])
        self.assertEqual(({row['status'] for row in rejected['items']}, rejected['total'], rejected['view']),
                         ({'rejected'}, 2, 'rejected'))
        self.assertEqual({row['id']: row['gain'] for row in rejected['items']},
                         {edge_id: gain_by_definition(self.project, edge_id)[0] for edge_id in ('e_j00', 'e_j01')})
        for view in ('deferred', 'batched'):
            self.assertEqual(self.find(view=view), {'kind': 'suggested_edges', 'view': view, 'items': [], 'total': 0,
                                                    'limit': 50, 'offset': 0, 'lanes': []})
            with self.assertRaises(ValueError):  # the arguments are still checked
                self.find(view=view, pair='L9-L1')
            with self.assertRaises(NotFoundError):  # and an ID of no Node is not an empty page here either
                self.find(view=view, node='n_nobody_here')
            self.assertEqual(self.find(view=view, node='n_hub_a')['total'], 0)

    def test_the_command_of_a_view_lists_the_status_that_view_shows(self):
        cli = lambda **arguments: gui_review.find_payload(self.ctx, 'suggested_edges', **arguments)['gui']['cli']  # noqa: E731
        self.assertEqual(cli(), self.ctx.cli('edges', '--status', 'suggested'))
        self.assertEqual(cli(view='rejected'), self.ctx.cli('edges', '--status', 'rejected'))
        self.assertIn('edges --status rejected', cli(view='rejected', pair='L3-L2'))
        self.assertNotEqual(cli(view='rejected'), cli())

    def test_narrowing_leaves_rows_out_and_keeps_the_order(self):
        def kept(test):
            query = ModelQuery(self.project)
            return [edge_id for edge_id in self.EXPECTED if test(query.get_edge(edge_id), query)]

        layers = lambda edge, query: (query.get_node(edge['from'])['layer'], query.get_node(edge['to'])['layer'])  # noqa: E731
        pair = self.find(pair='L3-L1')
        self.assertEqual([row['id'] for row in pair['items']], ['e_c01', 'e_x08', 'e_x02', 'e_x03', 'e_x09', 'e_x00', 'e_r02'])
        self.assertEqual([row['id'] for row in pair['items']], kept(lambda edge, query: layers(edge, query) == ('L3', 'L1')))
        self.assertEqual((pair['total'], pair['lanes']), (7, [{'id': 'L3-L1-constrained_by', 'rows': 1},
                                                              {'id': 'L3-L1-depends_on', 'rows': 5},
                                                              {'id': 'L3-L1-related_to', 'rows': 1}]))
        self.assertEqual(self.ids(pair='L1-L3'), ['e_w01'])  # from layer first: not the same as L3-L1
        self.assertEqual(self.ids(pair='L3-L1', type='depends_on'), ['e_x08', 'e_x02', 'e_x03', 'e_x09', 'e_x00'])
        self.assertEqual(self.ids(type='related_to'), ['e_r01', 'e_r02'])
        self.assertEqual(self.ids(type='verifies'), [])
        self.assertEqual(self.ids(node='n_hub_a'), ['e_i01', 'e_c01', 'e_x09', 'e_w01', 'e_r02'])  # as `to` and as `from`
        self.assertEqual(self.ids(node='n_hub_a'), kept(lambda edge, query: 'n_hub_a' in (edge['from'], edge['to'])))
        self.assertEqual(self.ids(node='n_hub_a', type='depends_on'), ['e_x09'])
        self.assertEqual(self.ids(node='n_six', view='rejected'), ['e_j00'])
        self.assertEqual(self.ids(pair='L3-L2', view='rejected'), ['e_j01'])
        # A group cut by the narrowing counts the rows that stay; the hub's place still comes from the whole view.
        (row,) = self.find(node='n_src_0', type='depends_on')['items']
        self.assertEqual((row['id'], row['hubRows'], row['hubGain'], row['gain']), ('e_x03', 1, 5, 0))
        every = self.find()
        self.assertEqual(sum(lane['rows'] for lane in every['lanes']), every['total'])
        self.assertEqual([lane['id'] for lane in every['lanes']],
                         ['L6-L0-depends_on', 'L2-L1-implements', 'L3-L1-constrained_by', 'L3-L1-depends_on',
                          'L1-L2-depends_on', 'L1-L3-constrained_by', 'L2-L3-depends_on', 'L3-L0-related_to', 'L3-L1-related_to'])

    def test_arguments_that_are_not_accepted_are_invalid_input(self):
        find = lambda *args, **kwargs: gui_review.find_payload(self.ctx, *args, **kwargs)  # noqa: E731
        for kind in (None, '', 'nodes', 'suggested_edge'):
            with self.assertRaisesRegex(ValueError, 'kind must be one of: suggested_edges'):
                find(kind)
        for bad in ({'view': 'all'}, {'view': 'confirmed'}, {'type': 'uses'}, {'pair': 'L1L2'}, {'pair': 'L7-L1'},
                    {'pair': 'L1-L2-L3'}, {'pair': 'other-L1'}, {'pair': 'l1-l2'}, {'node': 'x'}, {'node': 'n bad id'},
                    {'limit': '51'}, {'limit': '-1'}, {'limit': '1.5'}, {'limit': 'ten'}, {'offset': '-1'}, {'offset': 'x'},
                    {'reach': 'n_dom_002'}, {'reach': ''}):
            with self.assertRaises(ValueError, msg=bad):
                self.find(**bad)
        with self.assertRaises(NotFoundError):  # a well-formed ID of no Node is not an empty list
            self.find(node='n_nobody_here')
        # Blank values are the argument left out; the page size and the offset are used as given.
        self.assertEqual(self.ids(view='', pair='', type='', node='', limit='', offset=''), self.EXPECTED)
        self.assertEqual(self.ids(limit='3', offset='2'), self.EXPECTED[2:5])
        counted = self.find(limit='0')
        self.assertEqual((counted['items'], counted['total'], counted['limit']), ([], 13, 0))
        self.assertEqual((self.find(offset='500')['items'], self.find(offset='500')['total']), ([], 13))
        # A Node whose record is broken is not "no such Node": it answers as a broken record does on every route.
        self.node('n_torn', 'L9')  # no such layer: the record does not validate
        self.reread()
        for view in ('queue', 'deferred'):
            with self.assertRaises(BrokenRecordError):
                self.find(view=view, node='n_torn')
        self.serve()
        self.assertEqual(self.get('/api/find?kind=suggested_edges&node=n_torn', 400)['error']['code'], 'BROKEN_RECORD')

    def test_the_edge_types_are_the_schemas(self):
        self.assertEqual(set(gui_review.EDGE_TYPES), set(bundled_schema('edge')['properties']['type']['enum']))

    def test_the_order_and_gains_are_computed_once_per_snapshot(self):
        first = gui_review.find_payload(self.ctx, 'suggested_edges')
        self.assertFalse(first['gui']['cached'])
        self.assertEqual((first['gui']['snapshotHash'], first['gui']['generation']),
                         (self.ctx.cache.snapshot_hash, self.ctx.cache.generation))
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('impact computed again')):
            again = gui_review.find_payload(self.ctx, 'suggested_edges', pair='L3-L1')
            self.assertTrue(again['gui']['cached'])
            self.assertTrue(gui_review.summary_payload(self.ctx)['gui']['cached'])
            self.assertEqual(gui_review.find_payload(self.ctx, 'suggested_edges', view='rejected')['result']['total'], 2)
        # A changed model is a new snapshot: the next request computes it again and shows the change.
        self.edge('e_new', 'n_src_c', 'n_hub_z')
        self.ctx.cache.current(force=True)
        changed = gui_review.find_payload(self.ctx, 'suggested_edges')
        self.assertFalse(changed['gui']['cached'])
        self.assertEqual(changed['gui']['generation'], first['gui']['generation'] + 1)
        self.assertEqual([row['id'] for row in changed['result']['items']][:2], ['e_new', 'e_z01'])  # n_src_c is L3, n_six L6
        self.assertEqual(self.summary()['total'], 14)

    def test_the_first_evidence_request_of_a_snapshot_computes_the_gains_when_no_list_came_before_it(self):
        self.summary()
        self.assertEqual(self.evidence('e_x08')['result']['edge']['gain'], 5)
        rejected = gain_by_definition(self.project, 'e_j01')[0]
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('impact computed again')):
            page = gui_review.find_payload(self.ctx, 'suggested_edges')
            self.assertTrue(page['gui']['cached'])
            self.assertEqual([row['id'] for row in page['result']['items']], self.EXPECTED)
            self.assertEqual(self.evidence('e_j01')['result']['edge']['gain'], rejected)

    def test_a_changed_model_gives_the_rows_listed_before_their_new_gains_and_places(self):
        before = {row['id']: row for row in self.find()['items']}
        self.assertEqual([(before[edge_id]['gain'], before[edge_id]['fillsEmpty'], before[edge_id]['hubGain'])
                          for edge_id in ('e_i01', 'e_x00')], [(1, True, 1), (3, True, 3)])
        self.assertEqual(self.EXPECTED[3:8], ['e_x08', 'e_x02', 'e_x03', 'e_x09', 'e_x00'])
        # Between two reads e_x09 is confirmed, so Nodes now depend on n_hub_a, and n_src_4 gets two more dependents.
        self.edge('e_x09', 'n_src_3', 'n_hub_a', status='confirmed', revision=2)
        self.dependents('n_src_4', 4)
        self.ctx.cache.current(force=True)
        after = self.find()['items']
        rows = {row['id']: row for row in after}
        self.assertNotIn('e_x09', rows)
        # e_i01 still adds one Node to impact(n_hub_a), which is no longer empty: nothing of the old snapshot is kept.
        self.assertEqual((rows['e_i01']['gain'], rows['e_i01']['fillsEmpty']), (1, False))
        # e_x00 now brings n_src_4 and its four dependents; its hub ties with n_hub_b and follows it by Node ID.
        self.assertEqual((rows['e_x00']['gain'], rows['e_x00']['hubGain'], rows['e_x00']['fillsEmpty']), (5, 5, True))
        self.assertEqual([row['id'] for row in after][3:7], ['e_x08', 'e_x02', 'e_x03', 'e_x00'])
        for row in after:
            gain, now = gain_by_definition(self.project, row['id'])
            self.assertEqual((row['gain'], row['fillsEmpty']), (gain, gain > 0 and not now), row['id'])
        # The same answer as a server started on the files as they are now.
        self.assertEqual(after, gui_review.find_payload(self.reread(), 'suggested_edges')['result']['items'])


class ClosesCycleTests(ReviewCase):
    """`closesCycle` of a row, held against Core itself: compile refuses to confirm that one Edge exactly when the row says so.

    The fixture's confirmed Edges: prd -> dom, ux -> dom, arc -> dom (constrained_by), feat -> prd (implements).
    """

    def setUp(self):
        super().setUp()
        self.edge('e_close', DOM, FEAT)  # dom already reaches back from feat over two confirmed Edges (feat -> prd -> dom)
        self.edge('e_back', DOM, PRD)  # straight back along the confirmed e_001
        self.edge('e_mixed', DOM, ARC, type='implements')  # the way back is of another type: constrained_by
        self.edge('e_again', DOM, FEAT, type='implements', status='rejected')  # a rejected Edge, were it opened again
        self.edge('e_rel', DOM, FEAT, type='related_to')  # related_to is no dependency: it closes nothing
        self.edge('e_fine', UX, PRD)  # prd does not depend on ux
        self.edge('e_one', ARC, UX)  # a suggested pair: each alone closes nothing
        self.edge('e_two', UX, ARC)
        self.edge('e_step', PRD, UX, type='constrained_by')  # with e_far a way round, but only over suggested Edges
        self.edge('e_far', UX, FEAT, type='constrained_by')

    def refusal(self, row):
        """What Core's compile says to a Proposal that confirms this one Edge: None when it compiles, else the error."""
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_confirm_{row["id"]}',
                    'status': 'ready', 'summary': 'Confirm one reviewed Edge', 'questions': [],
                    'operations': [{'opId': 'op_confirm', 'action': 'update_edge', 'edgeId': row['id'],
                                    'expectedRevision': row['revision'], 'basis': 'user_explicit', 'reason': 'Reviewed',
                                    'changes': [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}]}]}
        try:
            compile_proposal(proposal, self.project)
        except CompileError as error:
            return str(error)
        return None

    def test_a_row_says_whether_core_would_refuse_to_confirm_it_alone_as_a_new_cycle(self):
        self.assertTrue(self.summary()['canPrepare'])
        rows = self.find()['items'] + self.find(view='rejected')['items']
        self.assertEqual(len(rows), 10)
        for row in rows:
            refused = self.refusal(row)
            if row['closesCycle']:
                self.assertIn('new confirmed dependency cycle', str(refused), row['id'])
                self.assertIn(f'-[{row["id"]} {row["type"]}]->', refused)
            else:
                self.assertIsNone(refused, row['id'])
        self.assertEqual(sorted(row['id'] for row in rows if row['closesCycle']), ['e_again', 'e_back', 'e_close', 'e_mixed'])
        by_id = {row['id']: row for row in rows}
        # Only the direct pair has a reverse Edge to show; the longer way back has the flag alone.
        self.assertEqual((by_id['e_back']['reverse']['id'], by_id['e_close']['reverse'], by_id['e_one']['reverse']['cycle']),
                         ('e_001', None, True))
        # The mark moves nothing: the row keeps the gain of the definition, its flags and so its place.
        gain, now = gain_by_definition(self.project, 'e_close')
        self.assertEqual((by_id['e_close']['gain'], by_id['e_close']['fillsEmpty'], by_id['e_close']['why']),
                         (gain, gain > 0 and not now, ['propagates', 'hub_gain', 'gain']))
        self.assertEqual((gain, now), (4, set()))

    def test_a_row_that_closes_a_cycle_stands_where_its_gain_puts_it_and_its_hub_counts_that_gain(self):
        """The order is that of docs/gui.md (검토 큐 응답) for every row: the mark is the warning, and it takes nothing from the gain."""
        # Two more rows in the lane of e_close (L1 -> L6 depends_on), each with a smaller gain and each before it by
        # Edge ID: e_a_same has the same hub; e_a_other has a hub of its own whose Node ID comes before that hub's.
        self.node('n_aaa', 'L1')
        self.node('n_a_six', 'L6')
        self.edge('e_a_same', 'n_aaa', FEAT)
        self.edge('e_a_other', 'n_aaa', 'n_a_six')
        self.reread()
        rows = self.find(pair='L1-L6', type='depends_on')['items']
        gain, _ = gain_by_definition(self.project, 'e_close')
        self.assertEqual(gain, 4)  # the largest of the lane
        # First of its lane, by key 5 (its gain is its hub's largest: without it the hub n_a_six would lead) and
        # by key 6 (inside the hub: without it e_a_same would lead).
        self.assertEqual([row['id'] for row in rows], ['e_close', 'e_a_same', 'e_a_other'])
        self.assertEqual([(row['closesCycle'], row['gain'], row['hubGain'], row['hub']) for row in rows],
                         [(True, gain, gain, FEAT), (False, 1, gain, FEAT), (False, 1, 1, 'n_a_six')])
        self.assertEqual(rows[0]['why'], ['propagates', 'hub_gain', 'gain'])
        self.assertIn('new confirmed dependency cycle', self.refusal(rows[0]))  # and Core still refuses that one Edge
        # The same place in the whole queue: the first row of its lane there too.
        lane = [row['id'] for row in self.find()['items'] if row['lane'] == 'L1-L6-depends_on']
        self.assertEqual(lane, ['e_close', 'e_a_same', 'e_a_other'])

    def test_the_evidence_answer_carries_the_same_flag_and_a_confirmed_edge_on_a_cycle_has_it(self):
        self.assertEqual([self.evidence(edge_id)['result']['edge']['closesCycle'] for edge_id in ('e_close', 'e_fine', 'e_rel')],
                         [True, False, False])
        self.assertFalse(self.evidence('e_004')['result']['edge']['closesCycle'])  # confirmed, on no cycle
        self.edge('e_close', DOM, FEAT, status='confirmed', revision=2)
        self.reread()
        self.assertEqual(self.summary()['prepareBlocked']['reason'], 'confirmed_cycle')
        self.assertEqual([self.evidence(edge_id)['result']['edge']['closesCycle'] for edge_id in ('e_close', 'e_004', 'e_002')],
                         [True, True, False])

    def test_the_impact_of_a_node_is_searched_once_per_snapshot(self):
        impact, searched = ModelQuery.impact, []

        def counting(query, root, *args, **kwargs):
            if kwargs.get('edges') is None:
                searched.append(root)
            return impact(query, root, *args, **kwargs)

        with patch.object(ModelQuery, 'impact', counting):
            self.find()
            self.find(view='rejected')
            self.evidence('e_close')
            self.evidence('e_001')
        self.assertEqual(sorted(searched), sorted({DOM, PRD, UX, ARC, FEAT}))  # every end Node of a row, each once


class PagingTests(ReviewCase):
    def setUp(self):
        super().setUp()
        for number in range(120):  # one lane (L5 to L4), one hub, equal gains: the Edge ID alone orders them
            self.edge(f'e_page_{number:03d}', self.node(f'n_page_{number:03d}', 'L5'), ARC)
        self.edge('e_other', UX, PRD)

    def test_a_page_is_fifty_rows_and_pages_neither_overlap_nor_skip(self):
        whole = [row['id'] for row in gui_review.current_index(self.ctx, self.ctx.cache.current()).ranked()['queue']]
        self.assertEqual(len(whole), 121)
        pages = [self.find(offset=str(offset)) for offset in (0, 50, 100, 150)]
        self.assertEqual([len(page['items']) for page in pages], [50, 50, 21, 0])
        self.assertEqual([(page['total'], page['limit'], page['offset']) for page in pages],
                         [(121, 50, 0), (121, 50, 50), (121, 50, 100), (121, 50, 150)])
        seen = [row['id'] for page in pages for row in page['items']]
        self.assertEqual(seen, whole)
        self.assertEqual(len(set(seen)), 121)
        self.assertEqual(seen, ['e_other'] + [f'e_page_{number:03d}' for number in range(120)])  # to L2 before to L4
        with self.assertRaises(ValueError):
            self.find(limit='51')
        # A hub that spans pages says how many rows it has in all.
        self.assertEqual({row['hubRows'] for row in pages[1]['items']}, {120})
        # Smaller pages walk the same order.
        walked = [row['id'] for offset in range(0, 121, 7) for row in self.find(limit='7', offset=str(offset))['items']]
        self.assertEqual(walked, whole)


class SummaryTests(ReviewCase):
    def test_the_summary_counts_lanes_in_priority_order(self):
        priority_fixture(self)
        summary = self.summary()
        self.assertEqual({key: summary[key] for key in ('total', 'batchMax', 'views', 'canPrepare', 'prepareBlocked', 'validation')},
                         {'total': 13, 'batchMax': 50, 'views': {'queue': 13, 'deferred': 0, 'batched': 0, 'rejected': 2},
                          'canPrepare': True, 'prepareBlocked': None, 'validation': 'passed'})
        self.assertEqual(gui_review.REVIEW_BATCH_MAX, 50)
        lanes = {lane['id']: lane for lane in summary['lanes']}
        # ux -> dom (the fixture's e_002) is the lane's one confirmed Edge beside the five suggested ones.
        self.assertEqual(lanes['L3-L1-depends_on'],
                         {'id': 'L3-L1-depends_on', 'from': 'L3', 'to': 'L1', 'type': 'depends_on', 'suggested': 5,
                          'confirmed': 1, 'rejected': 0, 'remaining': 5, 'progress': round(1 / 6, 4), 'place': 4})
        self.assertEqual(lanes['L6-L1-depends_on'],
                         {'id': 'L6-L1-depends_on', 'from': 'L6', 'to': 'L1', 'type': 'depends_on', 'suggested': 0,
                          'confirmed': 0, 'rejected': 1, 'remaining': 0, 'progress': 1.0, 'place': None})
        self.assertEqual((lanes['L3-L1-implements']['confirmed'], lanes['L3-L1-implements']['progress']), (2, 1.0))
        # Every Edge between two readable Nodes is counted once.
        edges = ModelQuery(self.project).edges.values()
        for status in ('suggested', 'confirmed', 'rejected'):
            self.assertEqual(sum(lane[status] for lane in summary['lanes']), sum(edge['status'] == status for edge in edges))
        # Lanes with something left, in the order the list walks them; the others have no place.
        queue_lanes = [lane['id'] for lane in self.find()['lanes']]
        self.assertEqual([lane['id'] for lane in sorted((lane for lane in summary['lanes'] if lane['place']),
                                                         key=lambda lane: lane['place'])], queue_lanes)
        self.assertEqual([lane['place'] for lane in summary['lanes'] if lane['place']], list(range(1, 10)))
        self.assertEqual({lane['id']: lane['rows'] for lane in self.find()['lanes']},
                         {lane['id']: lane['remaining'] for lane in summary['lanes'] if lane['remaining']})
        related = [at for at, lane in enumerate(summary['lanes']) if lane['type'] == 'related_to']
        self.assertEqual(related, list(range(len(summary['lanes']) - len(related), len(summary['lanes']))))
        payload = gui_review.summary_payload(self.ctx)
        self.assertEqual(payload['gui']['snapshotHash'], gui_api.project_payload(self.ctx)['result']['snapshotHash'])
        self.assertIn('validate', payload['gui']['cli']['validate'])

    def test_the_summary_alone_runs_no_impact_search(self):
        # The page reads the summary for the number on the tab every time it reads the model, whichever tab is open.
        priority_fixture(self)
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('an impact search for the summary')):
            first = gui_review.summary_payload(self.ctx)
            again = gui_review.summary_payload(self.ctx)
        self.assertEqual((first['gui']['cached'], again['gui']['cached']), (False, True))
        self.assertEqual((first['result']['total'], first['result']['views']),
                         (13, {'queue': 13, 'deferred': 0, 'batched': 0, 'rejected': 2}))
        # The gains and the orders are computed by the first list request, once; the summary's numbers stay as they were.
        page = gui_review.find_payload(self.ctx, 'suggested_edges')
        self.assertEqual((page['gui']['cached'], page['result']['items'][3]['id'], page['result']['items'][3]['gain']),
                         (False, 'e_x08', 5))
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('impact computed again')):
            self.assertTrue(gui_review.find_payload(self.ctx, 'suggested_edges', view='rejected')['gui']['cached'])
            later = gui_review.summary_payload(self.ctx)
        self.assertEqual((later['gui']['cached'], later['result']), (True, first['result']))
        self.assertEqual({lane['id']: lane['remaining'] for lane in first['result']['lanes'] if lane['remaining']},
                         {lane['id']: lane['rows'] for lane in page['result']['lanes']})
        # A changed model: the summary alone again needs no search, also when it finds a confirmed cycle.
        self.edge('e_loop', DOM, FEAT, status='confirmed')
        self.ctx.cache.current(force=True)
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('an impact search for the summary')):
            changed = gui_review.summary_payload(self.ctx)
        self.assertEqual((changed['gui']['cached'], changed['result']['prepareBlocked']['reason']), (False, 'confirmed_cycle'))

    def test_a_batch_cannot_be_prepared_on_an_invalid_model(self):
        self.edge('e_fine', UX, PRD)
        self.assertTrue(self.summary()['canPrepare'])
        self.edge('e_self', UX, UX)  # Core prohibits an Edge from a Node to itself
        self.reread()
        summary, project = self.summary(), gui_api.project_payload(self.ctx)['result']
        self.assertEqual(project['validation']['status'], 'failed')
        self.assertEqual((summary['canPrepare'], summary['validation']), (False, 'failed'))
        self.assertEqual(summary['prepareBlocked'], {'reason': 'invalid_model', 'errors': len(project['validation']['errors'])})
        self.assertEqual(self.ids(), ['e_fine', 'e_self'])  # the readable Edges are still listed

    def test_a_batch_cannot_be_prepared_while_confirmed_edges_hold_a_cycle(self):
        # feat -> prd -> dom are confirmed in the fixture; dom -> feat closes the walk. Two Edges join dom to feat.
        self.edge('e_loop_b', DOM, FEAT, type='constrained_by', status='confirmed')
        self.edge('e_loop_a', DOM, FEAT, status='confirmed')
        self.edge('e_fine', UX, PRD)
        summary, project = self.summary(), gui_api.project_payload(self.ctx)['result']
        self.assertEqual((project['validation']['status'], summary['validation']), ('passed', 'passed'))  # a warning only
        self.assertFalse(summary['canPrepare'])
        blocked = summary['prepareBlocked']
        self.assertEqual(set(blocked), {'reason', 'nodeIds', 'nodeKeys', 'edgeIds'})
        self.assertEqual(blocked['reason'], 'confirmed_cycle')
        nodes, edges = blocked['nodeIds'], blocked['edgeIds']
        # The same Nodes by the key a person reads, in the same order.
        self.assertEqual(blocked['nodeKeys'], [json.loads((self.project / f'model/nodes/{node}.json').read_text(encoding='utf-8'))['key'] for node in nodes])
        self.assertEqual((nodes[0], set(nodes), len(nodes)), (nodes[-1], {DOM, FEAT, PRD}, 4))
        self.assertEqual(set(edges), {'e_loop_a', 'e_004', 'e_001'})  # the lowest ID of the two that join dom to feat
        query = ModelQuery(self.project)
        for edge_id, source, target in zip(edges, nodes, nodes[1:]):
            edge = query.get_edge(edge_id)
            self.assertEqual((edge['from'], edge['to'], edge['status']), (source, target, 'confirmed'))
        self.assertEqual(self.summary()['total'], 1)  # the queue itself still answers

    def test_an_invalid_model_is_reported_before_a_confirmed_cycle_when_both_hold(self):
        self.edge('e_loop', DOM, FEAT, status='confirmed')  # closes feat -> prd -> dom
        self.assertEqual(self.summary()['prepareBlocked']['reason'], 'confirmed_cycle')
        self.edge('e_self', UX, UX)  # and now the model does not validate either
        self.reread()
        summary, project = self.summary(), gui_api.project_payload(self.ctx)['result']
        self.assertEqual(project['validation']['status'], 'failed')
        self.assertEqual((summary['canPrepare'], summary['prepareBlocked']),
                         (False, {'reason': 'invalid_model', 'errors': len(project['validation']['errors'])}))

    def test_suggested_and_related_edges_make_no_cycle(self):
        self.edge('e_back', DOM, FEAT)  # suggested: not a confirmed cycle
        self.edge('e_rel', DOM, FEAT, type='related_to', status='confirmed')  # related_to is no dependency
        self.assertEqual((self.summary()['canPrepare'], self.summary()['prepareBlocked']), (True, None))


class EvidenceTests(ReviewCase):
    def test_the_creating_changeset_is_found_with_the_operations_source_refs(self):
        refs = ['user-input:case-hold-request', 'free text about the rule']
        change, _ = self.commit([self.link('op_cited', UX, PRD, refs=refs), self.link('op_plain', ARC, PRD)],
                                'prop_review_evidence', summary='Link the flow to its requirement')
        cited, plain = self.edge_id(UX, PRD), self.edge_id(ARC, PRD)
        operation = {op['targetId']: op for op in change['operations'] if op['entity'] == 'edge'}
        payload = self.evidence(cited)
        result = payload['result']
        self.assertEqual(set(result), {'edge', 'changeSet', 'sourceRefs', 'evidence'})
        stored = json.loads((self.project / f'changes/{change["id"]}.json').read_text(encoding='utf-8'))
        self.assertEqual(result['changeSet'], {'id': change['id'], 'appliedAt': stored['appliedAt'], 'createdAt': stored['createdAt'],
                                               'summary': 'Link the flow to its requirement', 'operationId': operation[cited]['id']})
        self.assertEqual(result['sourceRefs'], refs)
        # No ledger: nothing can be named as a section, nothing is offered instead, the citations stay as written.
        self.assertEqual(result['evidence'], {'ledger': False, 'fallback': False, 'batchId': None, 'sections': [],
                                              'sectionTotal': 0, 'unresolved': refs, 'error': None})
        self.assertEqual(payload['gui']['cli'], {'history': self.ctx.cli('log', '--entity', 'edge', '--target', cited),
                                                 'changeSet': self.ctx.cli('trace', change['id'])})
        self.assertEqual((payload['gui']['snapshotHash'], payload['gui']['generation']),
                         (self.ctx.cache.snapshot_hash, self.ctx.cache.generation))
        other = self.evidence(plain)['result']
        self.assertEqual((other['changeSet']['id'], other['changeSet']['operationId'], other['sourceRefs']),
                         (change['id'], operation[plain]['id'], []))
        self.assertEqual(other['evidence']['unresolved'], [])

    def test_the_edge_part_is_the_row_with_the_whole_reason_and_both_nodes(self):
        self.node('n_far', 'L5', summary='A Node with a summary')
        self.edge('e_long', 'n_far', ARC, reason='근거 ' * 200)
        self.edge('e_back', ARC, 'n_far', type='constrained_by', status='confirmed')
        row = self.find()['items'][0]
        edge = self.evidence('e_long')['result']['edge']
        self.assertEqual(set(edge), (ROW_KEYS - {'hubGain', 'hubRows', 'why'}) | {'origin'})
        self.assertEqual((len(edge['reason']), edge['reasonTruncated'], len(row['reason']), row['reasonTruncated']),
                         (600, False, 240, True))
        for key in ('id', 'revision', 'type', 'status', 'gain', 'fillsEmpty', 'closesCycle', 'reverse', 'reverseOthers', 'hub', 'lane'):
            self.assertEqual(edge[key], row[key], key)
        self.assertEqual(edge['origin'], 'ai')
        query = ModelQuery(self.project)
        for side, node_id in (('from', 'n_far'), ('to', ARC)):
            node = query.get_node(node_id)
            self.assertEqual(edge[side], {**{key: node[key] for key in NODE_KEYS}, 'revision': node['revision'],
                                          'summary': node.get('summary'), 'content': node['content'], 'standing': 'confirmed' if node['lifecycle'] in ('review', 'approved') else node['lifecycle']})
        self.assertEqual((edge['from']['summary'], edge['to']['summary']), ('A Node with a summary', None))
        # An Edge that is not in any list answers too: the confirmed reverse Edge can be opened from its pair.
        back = self.evidence('e_back')['result']
        self.assertEqual((back['edge']['status'], back['edge']['gain'], back['edge']['fillsEmpty']), ('confirmed', 0, False))
        self.assertEqual(back['edge']['reverse'], {'id': 'e_long', 'type': 'depends_on', 'status': 'suggested', 'cycle': True})
        # Written as a file, never by a ChangeSet: no creating ChangeSet, and no trace command for one.
        self.assertEqual((back['changeSet'], back['sourceRefs']), (None, []))
        self.assertEqual(set(self.evidence('e_back')['gui']['cli']), {'history'})

    def test_an_unknown_edge_is_not_found_and_a_binding_is_not_an_edge(self):
        self.edge('e_lost', 'n_missing_end', PRD)  # a readable Edge whose `from` Node does not exist
        for edge_id in ('e_nope', DOM, 'a_0175f410da4e566b8d14816a4e67a4a3', 'chg_0042'):
            with self.assertRaises(NotFoundError, msg=edge_id):
                self.evidence(edge_id)
        with self.assertRaisesRegex(NotFoundError, 'e_lost is not in the review queue'):
            self.evidence('e_lost')
        self.assertEqual((self.ids(), self.summary()['total']), ([], 0))  # and it is no row
        (self.project / 'model/edges/e_torn.json').write_text('{"id": "e_torn", ', encoding='utf-8')
        self.reread()
        with self.assertRaises(BrokenRecordError):
            self.evidence('e_torn')

    def test_cited_sections_are_named_with_a_ledger_and_code_stays_at_file_and_unit_names(self):
        bulk, refs, artifact_id, cited, _ = self.cited_model()
        found = self.evidence(cited, bulk)['result']
        self.assertEqual(found['sourceRefs'], refs)
        evidence = found['evidence']
        self.assertEqual({key: evidence[key] for key in ('ledger', 'fallback', 'batchId', 'sectionTotal', 'unresolved', 'error')},
                         {'ledger': True, 'fallback': False, 'batchId': 'b_one', 'sectionTotal': 2,
                          'unresolved': ['scan:inventory', 'spoken in a meeting'], 'error': None})
        self.assertEqual(evidence['sections'], [
            {'id': self.rules['id'], 'path': 'NOTES.md', 'anchor': self.rules['anchor'], 'headingPath': ['Notes', 'Rules'],
             'wholeFile': False, 'artifactId': None, 'units': [], 'unitTotal': 0},
            {'id': self.code['id'], 'path': 'src/cart.ts', 'anchor': None, 'headingPath': [], 'wholeFile': True,
             'artifactId': artifact_id, 'units': ['addItem', 'removeItem'], 'unitTotal': 2}])
        # Nothing of the file itself: no text, no line numbers, no hash of its bytes.
        text = json.dumps(found, ensure_ascii=False)
        for leaked in ('lineStart', 'lineEnd', 'export function', 'filler', 'sha256', 'rule text'):
            self.assertNotIn(leaked, text)

    def test_an_operation_without_source_refs_falls_back_to_its_batch_only_with_a_ledger(self):
        bulk, _, _, cited, plain = self.cited_model()
        with_ledger = self.evidence(plain, bulk)['result']
        self.assertEqual(with_ledger['sourceRefs'], [])
        self.assertEqual({key: with_ledger['evidence'][key] for key in ('ledger', 'fallback', 'batchId', 'sectionTotal', 'unresolved')},
                         {'ledger': True, 'fallback': True, 'batchId': 'b_one', 'sectionTotal': 1, 'unresolved': []})
        self.assertEqual([section['id'] for section in with_ledger['evidence']['sections']], [self.rules['id']])
        # The same Edge on a server started without --ledger: no fallback, no section.
        without = self.evidence(plain, None)['result']
        self.assertEqual(without['changeSet'], with_ledger['changeSet'])
        self.assertEqual(without['evidence'], {'ledger': False, 'fallback': False, 'batchId': None, 'sections': [],
                                               'sectionTotal': 0, 'unresolved': [], 'error': None})
        # An operation that cites something is never given the batch's sections instead.
        self.assertFalse(self.evidence(cited, bulk)['result']['evidence']['fallback'])
        # An Edge no ChangeSet created has no batch to fall back to.
        self.edge('e_file_only', FEAT, ARC)
        self.reread()
        lone = self.evidence('e_file_only', bulk)['result']
        self.assertEqual((lone['changeSet'], lone['evidence']['fallback'], lone['evidence']['sections'], lone['evidence']['batchId']),
                         (None, False, [], None))

    def test_an_operation_whose_source_refs_name_no_section_is_not_given_its_batch_instead(self):
        bulk = self.sources()
        refs = ['spoken in a meeting', 'scan:inventory']
        self.commit([self.link('op_said', ARC, PRD, refs=refs)], 'prop_review_evidence')  # the Proposal of batch b_one
        said = self.edge_id(ARC, PRD)
        self.reread()
        # It cites something, though nothing the index holds: the citations stay as written, and the batch is only named.
        self.assertEqual(self.evidence(said, bulk)['result']['evidence'],
                         {'ledger': True, 'fallback': False, 'batchId': 'b_one', 'sections': [], 'sectionTotal': 0,
                          'unresolved': refs, 'error': None})

    def test_the_fallback_batch_is_the_one_that_links_the_proposal_else_the_first_that_dropped_it(self):
        from inspan.intake.ledger import link_batch, make_batch
        bulk = self.sources()
        index = json.loads(self.index_path.read_text(encoding='utf-8'))
        other = next(s for s in index['sections'] if s['path'] == 'NOTES.md' and s['headingPath'][-1:] == ['Other'])
        ledger = json.loads(self.ledger_path.read_text(encoding='utf-8'))
        ledger = link_batch(ledger, 'b_one', None, project=self.project)  # unlinked: b_one keeps the ID as a dropped one
        self.ledger_path.write_bytes(encode_json(ledger))
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')  # applied all the same
        plain = self.edge_id(ARC, PRD)
        self.reread()

        def fallback():
            found = self.evidence(plain, bulk)['result']['evidence']
            return found['fallback'], found['batchId'], [section['id'] for section in found['sections']]
        self.assertEqual(fallback(), (True, 'b_one', [self.rules['id']]))
        # b_two links the Proposal now and b_three dropped it too: the linking batch wins wherever it stands.
        ledger, _ = make_batch(ledger, index, section_ids=[other['id']], batch_id='b_two')
        ledger, _ = make_batch(ledger, index, section_ids=[self.code['id']], batch_id='b_three')
        by_id = {batch['batchId']: batch for batch in ledger['batches']}
        by_id['b_two']['proposalId'] = 'prop_review_evidence'
        by_id['b_three']['retiredProposalIds'] = ['prop_review_evidence']
        self.assertEqual([batch['batchId'] for batch in ledger['batches']], ['b_one', 'b_two', 'b_three'])
        self.ledger_path.write_bytes(encode_json(ledger))
        self.assertEqual(fallback(), (True, 'b_two', [other['id']]))

    def test_the_ledger_is_read_again_only_when_its_file_changed(self):
        bulk, _, _, cited, plain = self.cited_model()
        self.assertEqual(self.evidence(plain, bulk)['result']['evidence']['batchId'], 'b_one')
        with patch.object(gui_review.gui_overview, '_bulk_documents', side_effect=AssertionError('ledger read again')):
            self.assertEqual(self.evidence(cited, bulk)['result']['evidence']['sectionTotal'], 2)
            self.assertTrue(self.evidence(plain, bulk)['result']['evidence']['fallback'])
        ledger = json.loads(self.ledger_path.read_text(encoding='utf-8'))
        ledger['batches'][0]['batchId'] = 'b_renamed'
        self.ledger_path.write_bytes(encode_json(ledger))
        self.assertEqual(self.evidence(plain, bulk)['result']['evidence']['batchId'], 'b_renamed')

    def test_an_answer_carries_at_most_the_stated_number_of_sections_and_unit_names(self):
        bulk, _, _, cited, _ = self.cited_model()
        self.assertEqual((gui_review.SECTION_LIMIT, gui_review.UNIT_LIMIT), (100, 50))  # the numbers the contract states
        with patch.object(gui_review, 'UNIT_LIMIT', 1):
            code = self.evidence(cited, bulk)['result']['evidence']['sections'][1]
        self.assertEqual((code['units'], code['unitTotal']), (['addItem'], 2))
        with patch.object(gui_review, 'SECTION_LIMIT', 1):
            evidence = self.evidence(cited, bulk)['result']['evidence']
        self.assertEqual(([section['id'] for section in evidence['sections']], evidence['sectionTotal']), ([self.rules['id']], 2))

    def test_a_ledger_that_cannot_be_read_leaves_the_rest_of_the_answer(self):
        bulk = self.sources()
        change, _ = self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        plain = self.edge_id(ARC, PRD)
        self.reread()
        self.assertTrue(self.evidence(plain, bulk)['result']['evidence']['fallback'])
        moved = self.ledger_path.with_name('ledger.moved.json')
        self.ledger_path.rename(moved)
        result = self.evidence(plain, bulk)['result']
        self.assertEqual(result['changeSet']['id'], change['id'])
        self.assertEqual((result['evidence']['ledger'], result['evidence']['fallback'], result['evidence']['sections']),
                         (True, False, []))
        self.assertEqual(result['evidence']['error'], {'code': 'INVALID_INPUT', 'message': f'input file not found: {self.ledger_path}'})
        moved.rename(self.ledger_path)  # back again: read again, not remembered as broken
        self.assertTrue(self.evidence(plain, bulk)['result']['evidence']['fallback'])

    def test_a_failed_read_of_the_ledger_tables_is_not_remembered(self):
        ledger, index = self.sources()
        bulk = (ledger, index, self.app / 'sources')  # as `inspan gui --ledger --index --root`
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        plain = self.edge_id(ARC, PRD)
        self.reread()
        # The sources folder is away for a moment (a share not mounted yet): neither the model nor the two files change.
        away = self.app / 'sources.away'
        (self.app / 'sources').rename(away)
        failed = self.evidence(plain, bulk)['result']
        self.assertEqual((failed['evidence']['error']['code'], failed['evidence']['sections'], failed['evidence']['fallback']),
                         ('FOLDER_MISSING', [], False))
        self.assertIsNotNone(failed['changeSet'])
        away.rename(self.app / 'sources')
        found = self.evidence(plain, bulk)['result']['evidence']
        self.assertEqual((found['error'], found['fallback'], [section['id'] for section in found['sections']]),
                         (None, True, [self.rules['id']]))
        # What was read is kept as before: the next request reads neither file again.
        with patch.object(gui_review.gui_overview, '_bulk_documents', side_effect=AssertionError('ledger read again')):
            self.assertTrue(self.evidence(plain, bulk)['result']['evidence']['fallback'])

    def test_a_ledger_or_index_whose_content_cannot_be_parsed_is_parsed_once_until_a_file_changes(self):
        bulk = self.sources()
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        plain = self.edge_id(ARC, PRD)
        self.reread()
        read = gui_review.gui_overview._bulk_documents
        ask = lambda: self.evidence(plain, bulk)['result']['evidence']  # noqa: E731
        whole = self.index_path.read_bytes()
        with patch.object(gui_review.gui_overview, '_bulk_documents', side_effect=read) as reads:
            self.index_path.write_bytes(whole[:len(whole) // 2])  # cut short: no JSON any more
            first, second = ask(), ask()
            self.assertEqual(reads.call_count, 1, 'the cut index was read and parsed for each request')
            self.assertEqual((first['error']['code'], first['sections'], first['fallback']), ('INVALID_INPUT', [], False))
            self.assertEqual(second, first)
            self.index_path.write_bytes(whole)  # the file changed: read again, and the sections are back
            self.assertEqual((ask()['error'], ask()['fallback']), (None, True))
            self.assertEqual(reads.call_count, 2)
            # The same for a ledger that is JSON but no ledger: the error is of its content, the CLI's INVALID_LEDGER
            # (gui_overview._bulk_documents checks the ledger as it reads it).
            ledger = self.ledger_path.read_bytes()
            self.ledger_path.write_bytes(encode_json({'schemaVersion': '0.0.1'}))
            errors = [ask()['error'] for _ in range(3)]
            self.assertEqual([error['code'] for error in errors], ['INVALID_LEDGER'] * 3)
            self.assertIn("'batches' is a required property", errors[0]['message'])
            self.assertEqual(errors[1:], errors[:1] * 2)
            self.assertEqual(reads.call_count, 3)
            self.ledger_path.write_bytes(ledger)
            self.assertTrue(ask()['fallback'])
            self.assertEqual(reads.call_count, 4)

    def test_a_failed_read_whose_cause_may_lie_outside_the_two_files_is_asked_again_by_the_next_request(self):
        bulk = self.sources()
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        plain = self.edge_id(ARC, PRD)
        self.reread()
        from inspan.core.bulk_input import BulkInputError
        from inspan.core.query import InputFileError
        ask = lambda: self.evidence(plain, bulk)['result']['evidence']  # noqa: E731
        # Neither the model nor the two files change in this test: only what the read meets. Each case starts
        # as a server that has read nothing yet (tables that were read are kept, and nothing would be read).
        for passing, code in ((PermissionError(13, 'Permission denied'), 'INVALID_INPUT'),  # the file is locked for a moment
                              (InputFileError(f'input file not found: {self.index_path}'), 'INVALID_INPUT'),
                              (BulkInputError('FOLDER_MISSING', 'cannot open folder: sources'), 'FOLDER_MISSING'),
                              (BulkInputError('SOURCE_MISSING', 'a refusal this module does not know'), 'SOURCE_MISSING')):
            with self.subTest(error=type(passing).__name__, code=code):
                self.reread()
                with patch.object(gui_review.gui_overview, '_bulk_documents', side_effect=passing) as reads:
                    self.assertEqual([ask()['error']['code'] for _ in range(2)], [code, code])
                    self.assertEqual(reads.call_count, 2, 'an error that may pass was kept')
                self.assertEqual((ask()['error'], ask()['fallback']), (None, True), 'the cause is gone: the sections are back')
        # A refusal of the index's own content is kept like text that cannot be parsed.
        refused = BulkInputError('INVALID_INDEX', 'section IDs must be unique and line ranges ordered')
        self.reread()
        with patch.object(gui_review.gui_overview, '_bulk_documents', side_effect=refused) as reads:
            self.assertEqual([ask()['error']['code'] for _ in range(2)], ['INVALID_INDEX', 'INVALID_INDEX'])
            self.assertEqual(reads.call_count, 1)

    def test_a_source_ref_of_white_space_only_is_listed_as_unresolved(self):
        bulk = self.sources()
        refs = [' ', f'{self.rules["id"]} the rule', '\t\n', '\u3000']
        self.commit([self.link('op_blank', ARC, PRD, refs=refs)], 'prop_review_evidence')  # Core takes such an item
        blank = self.edge_id(ARC, PRD)
        self.reread()
        result = self.evidence(blank, bulk)['result']
        self.assertEqual(result['sourceRefs'], refs)
        self.assertEqual({key: result['evidence'][key] for key in ('fallback', 'sectionTotal', 'unresolved', 'error')},
                         {'fallback': False, 'sectionTotal': 1, 'unresolved': [' ', '\t\n', '\u3000'], 'error': None})
        self.assertEqual([section['id'] for section in result['evidence']['sections']], [self.rules['id']])
        self.assertEqual(self.evidence(blank)['result']['evidence']['unresolved'], refs)  # without a ledger: as written
        self.serve(bulk=bulk)
        self.assertEqual(self.get(f'/api/review/edges/{blank}')['result']['evidence']['unresolved'], [' ', '\t\n', '\u3000'])

    def test_the_changeset_index_is_read_once_per_snapshot(self):
        self.commit([self.link('op_one', UX, PRD)], 'prop_review_index')
        one = self.edge_id(UX, PRD)
        self.reread()
        self.assertEqual(self.evidence(one)['result']['changeSet']['summary'], 'Review fixture')
        with patch.object(gui_review, 'read_changes', side_effect=AssertionError('ChangeSets read again')):
            self.assertIsNotNone(self.evidence(one)['result']['changeSet'])
            self.assertIsNone(self.evidence('e_001')['result']['changeSet'])
        # A later ChangeSet is a new snapshot: its Edge is found without restarting.
        second, _ = self.commit([self.link('op_two', ARC, PRD, refs=['user-input:second'])], 'prop_review_again', summary='Second time')
        self.ctx.cache.current(force=True)
        result = self.evidence(self.edge_id(ARC, PRD))['result']
        self.assertEqual((result['changeSet']['id'], result['changeSet']['summary'], result['sourceRefs']),
                         (second['id'], 'Second time', ['user-input:second']))

    def test_a_changeset_index_read_from_a_store_that_has_moved_is_not_kept(self):
        change, _ = self.commit([self.link('op_one', UX, PRD)], 'prop_review_index')
        one = self.edge_id(UX, PRD)
        cache = self.reread().cache.current()
        index = gui_review.current_index(self.ctx, cache)
        # The store shows another stat signature than the one the model was read with: something was written since.
        moved = SimpleNamespace(signature=('another state',), generation=cache.generation, snapshot_hash=cache.snapshot_hash)
        self.assertEqual(index.creator(self.ctx, moved, one)['id'], change['id'])  # answered from what is there now
        self.assertIsNone(index.creators)
        self.assertEqual(index.creator(self.ctx, cache, one)['id'], change['id'])
        self.assertEqual(set(index.creators), {one})

    def test_the_creating_changeset_is_the_latest_live_one_that_created_the_edge(self):
        def change(change_id, applied, status='applied', action='create', target='e_made', **extra):
            return encode_json({'id': change_id, 'status': status, 'appliedAt': applied, 'createdAt': '2026-01-01T00:00:00Z',
                                'trigger': {'entity': 'edge', 'targetId': target, 'reason': f'summary of {change_id}'},
                                'operations': [{'id': 'op_node', 'entity': 'node', 'action': 'create', 'targetId': target},
                                               {'id': f'op_of_{change_id}', 'entity': 'edge', 'action': action,
                                                'targetId': target, **extra}]})

        snapshot = {
            'changes/chg_c_first.json': change('chg_c_first', '2026-02-01T00:00:00Z', sourceRefs=['old']),
            # Created again later (after a delete): this one made the Edge that is there now.
            'changes/chg_a_second.json': change('chg_a_second', '2026-03-01T00:00:00Z', sourceRefs=['new', 7]),
            'changes/chg_b_update.json': change('chg_b_update', '2026-04-01T00:00:00Z', action='update'),
            'changes/chg_d_planned.json': change('chg_d_planned', '2026-05-01T00:00:00Z', status='awaiting_approval'),
            'changes/chg_e_torn.json': b'{"id": ',
            'changes/chg_f_other.json': change('chg_f_other', '2026-01-15T00:00:00Z', status='verified', target='e_other'),
            'model/edges/e_made.json': change('chg_not_a_change', '2026-06-01T00:00:00Z'),
        }
        found = gui_review.creating_changesets(snapshot)
        self.assertEqual(found, {
            'e_made': {'id': 'chg_a_second', 'appliedAt': '2026-03-01T00:00:00Z', 'createdAt': '2026-01-01T00:00:00Z',
                       'summary': 'summary of chg_a_second', 'operationId': 'op_of_chg_a_second', 'sourceRefs': ['new']},
            'e_other': {'id': 'chg_f_other', 'appliedAt': '2026-01-15T00:00:00Z', 'createdAt': '2026-01-01T00:00:00Z',
                        'summary': 'summary of chg_f_other', 'operationId': 'op_of_chg_f_other', 'sourceRefs': []}})

    def test_a_changeset_without_an_applied_time_is_placed_by_its_created_time_and_equal_times_by_the_id(self):
        def change(change_id, target, applied=None, created='2026-01-01T00:00:00Z'):
            return encode_json({'id': change_id, 'status': 'applied', 'createdAt': created,
                                **({'appliedAt': applied} if applied else {}),
                                'operations': [{'id': f'op_of_{change_id}', 'entity': 'edge', 'action': 'create', 'targetId': target}]})

        snapshot = {
            # No applied time on the record: its created time places it, here after the one applied in March.
            'changes/chg_a_bare.json': change('chg_a_bare', 'e_bare', created='2026-05-01T00:00:00Z'),
            'changes/chg_b_march.json': change('chg_b_march', 'e_bare', applied='2026-03-01T00:00:00Z'),
            # The same time: the larger ChangeSet ID, whichever of the two is read first.
            'changes/chg_z_tie.json': change('chg_z_tie', 'e_tie', applied='2026-03-01T00:00:00Z'),
            'changes/chg_y_tie.json': change('chg_y_tie', 'e_tie', applied='2026-03-01T00:00:00Z'),
        }
        for read in (snapshot, dict(reversed(list(snapshot.items())))):
            found = gui_review.creating_changesets(read)
            self.assertEqual({target: entry['id'] for target, entry in found.items()}, {'e_bare': 'chg_a_bare', 'e_tie': 'chg_z_tie'})
        self.assertEqual((found['e_bare']['appliedAt'], found['e_bare']['createdAt']), (None, '2026-05-01T00:00:00Z'))


class RouteTests(ReviewCase):
    """The three routes over HTTP: status codes, the request checks every route has, and no write anywhere."""

    def test_the_routes_answer_and_refuse_as_the_contract_says(self):
        priority_fixture(self)
        self.serve()
        page = self.get('/api/find?kind=suggested_edges')
        self.assertEqual([row['id'] for row in page['result']['items']], QueueOrderTests.EXPECTED)
        self.assertEqual(set(page['gui']), {'snapshotHash', 'generation', 'cached', 'elapsedMs', 'cli'})
        self.assertEqual(page['gui']['snapshotHash'], self.get('/api/project')['result']['snapshotHash'])
        self.assertEqual(self.get('/api/find?kind=suggested_edges&view=rejected&pair=L3-L2')['result']['total'], 1)
        self.assertEqual(self.get('/api/find?kind=suggested_edges&node=n_hub_a&type=depends_on&limit=1')['result']['total'], 1)
        self.assertEqual(self.get('/api/find?kind=suggested_edges&view=batched')['result']['items'], [])
        for query in ('', '?kind=everything', '?kind=suggested_edges&view=all', '?kind=suggested_edges&pair=L1', '?kind=suggested_edges&type=x',
                      '?kind=suggested_edges&node=x', '?kind=suggested_edges&limit=51', '?kind=suggested_edges&offset=-1',
                      '?kind=suggested_edges&reach=n_dom_002', '?kind=suggested_edges&reach='):
            self.assertEqual(self.get('/api/find' + query, 400)['error']['code'], 'INVALID_INPUT', query)
        self.assertEqual(self.get('/api/find?kind=suggested_edges&node=n_nobody_here', 404)['error']['code'], 'NOT_FOUND')
        summary = self.get('/api/review/summary')
        self.assertEqual((summary['result']['total'], summary['result']['batchMax']), (13, 50))
        self.assertEqual(self.get('/api/review/edges/e_x08')['result']['edge']['gain'], 5)
        self.assertEqual(self.get('/api/review/edges/e_001')['result']['edge']['status'], 'confirmed')
        for edge_id in ('e_nope', DOM, 'a_0175f410da4e566b8d14816a4e67a4a3'):
            self.assertEqual(self.get(f'/api/review/edges/{edge_id}', 404)['error']['code'], 'NOT_FOUND', edge_id)
        self.assertEqual(self.get('/api/review/edges/x', 404)['error']['code'], 'NOT_FOUND')  # not an ID: no such route
        # The checks of every /api route: token, Origin, method.
        for path in ('/api/find?kind=suggested_edges', '/api/review/summary', '/api/review/edges/e_x08'):
            self.assertEqual(self.get(path, 403, token=False)['error']['code'], 'FORBIDDEN_ORIGIN', path)
            self.assertEqual(self.get(path, 403, headers={'Origin': 'http://evil.example'})['error']['code'], 'FORBIDDEN_ORIGIN')
            for method in ('POST', 'PUT', 'DELETE'):
                self.assertEqual(self.get(path, 405, method=method)['error']['code'], 'METHOD_NOT_ALLOWED', (method, path))
            self.assertEqual(self.request(path, method='HEAD'), (200, b''))

    def test_a_repeated_argument_uses_its_first_value_and_an_unknown_node_is_not_found_in_every_view(self):
        priority_fixture(self)
        self.serve()
        twice = self.get('/api/find?kind=suggested_edges&view=rejected&view=queue&limit=1&limit=50&kind=nodes')['result']
        self.assertEqual((twice['kind'], twice['view'], twice['limit'], twice['total'], len(twice['items'])),
                         ('suggested_edges', 'rejected', 1, 2, 1))
        self.assertEqual(self.get('/api/find?kind=everything&kind=suggested_edges', 400)['error']['code'], 'INVALID_INPUT')
        for view in ('queue', 'deferred', 'batched', 'rejected'):
            self.assertEqual(self.get(f'/api/find?kind=suggested_edges&view={view}&node=n_nobody_here', 404)['error']['code'],
                             'NOT_FOUND', view)

    def test_first_requests_that_come_at_once_compute_the_order_of_a_snapshot_once(self):
        priority_fixture(self)
        self.serve()
        ordered, built = gui_review.ReviewIndex.ordered, []

        def counting(index, edges):
            built.append(len(edges))
            return ordered(index, edges)

        paths = ['/api/find?kind=suggested_edges', '/api/review/summary', '/api/review/edges/e_x08',
                 '/api/find?kind=suggested_edges&view=rejected'] * 3
        start, answers = threading.Barrier(len(paths)), []

        def ask(path):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=60)
            try:
                start.wait(timeout=60)
                connection.request('GET', path, headers={'Host': f'127.0.0.1:{self.port}', 'X-Inspan-Token': self.token})
                response = connection.getresponse()
                answers.append((path, response.status, json.loads(response.read())))
            finally:
                connection.close()

        with patch.object(gui_review.ReviewIndex, 'ordered', counting):
            threads = [threading.Thread(target=ask, args=(path,)) for path in paths]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=120)
        self.assertEqual(sorted((path, status) for path, status, _ in answers), sorted((path, 200) for path in paths))
        self.assertEqual(sorted(built), [2, 13])  # one order of the rejected view and one of the queue, whoever came first
        queues = [answer['result']['items'] for path, _, answer in answers if path == paths[0]]
        self.assertEqual([[row['id'] for row in rows] for rows in queues], [QueueOrderTests.EXPECTED] * 3)
        self.assertEqual({answer['result']['total'] for path, _, answer in answers if path == paths[1]}, {13})

    def test_the_route_table_adds_the_review_reads_and_no_write(self):
        """With `--read-only`. What `inspan gui` adds without it is held in tests/test_gui_server.py (the allow list
        of POST routes)."""
        self.start('--read-only')
        table = [(method, pattern.pattern) for method, pattern, _ in self.server.app.table]
        self.assertEqual([route for route in table if route[0] != 'GET'], [('POST', '/api/export')])
        for path in ('/api/find', '/api/review/summary'):
            self.assertIn(('GET', path), table)
        self.assertEqual([pattern for _, pattern in table if pattern.startswith('/api/review/')],
                         ['/api/review/summary', '/api/review/edges/(?P<id>[A-Za-z0-9_-]{3,80})',
                          '/api/review/sessions', '/api/review/sessions/(?P<id>[A-Za-z0-9_-]{3,80})'])

    def files(self):
        """Every file below .inspan except the derived cache, with its bytes."""
        return {path.relative_to(self.project).as_posix(): path.read_bytes() for path in sorted(self.project.rglob('*'))
                if path.is_file() and path.relative_to(self.project).parts[0] != 'cache'}

    def test_the_review_routes_write_nothing(self):
        priority_fixture(self)
        evidence = self.sources()
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        plain = self.edge_id(ARC, PRD)
        before = self.files()
        ledger_before = (self.ledger_path.read_bytes(), self.index_path.read_bytes())
        self.assertGreater(len(before), 40)
        self.serve(bulk=evidence)
        for view in ('queue', 'deferred', 'batched', 'rejected'):
            for narrowing in ('', '&pair=L3-L1', '&type=related_to', '&node=n_hub_a', '&limit=5&offset=5', '&limit=0'):
                self.get(f'/api/find?kind=suggested_edges&view={view}{narrowing}')
        self.get('/api/find?kind=everything', 400)
        self.get('/api/review/summary')
        rows = self.get('/api/find?kind=suggested_edges')['result']['items'] + \
            self.get('/api/find?kind=suggested_edges&view=rejected')['result']['items']
        self.assertEqual(len(rows), 16)
        for row in rows:
            self.get(f"/api/review/edges/{row['id']}")
        self.assertTrue(self.get(f'/api/review/edges/{plain}')['result']['evidence']['fallback'])
        self.get('/api/review/edges/e_001')
        self.get('/api/review/edges/e_nope', 404)
        self.assertEqual(self.files(), before)
        self.assertEqual((self.ledger_path.read_bytes(), self.index_path.read_bytes()), ledger_before)
        self.assertFalse((self.app / 'design' / 'gui').exists())


def json_type(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, (int, float)):
        return 'integer' if isinstance(value, int) else 'number'
    if isinstance(value, str):
        return 'string'
    return 'array' if isinstance(value, list) else 'object'


def without_standing(value):
    """Compare pre-estimate response bytes while leaving all older fields in their original order."""
    if isinstance(value, list):
        return [without_standing(item) for item in value]
    if isinstance(value, dict):
        node = str(value.get('id', '')).startswith('n_') and 'lifecycle' in value
        return {key: without_standing(item) for key, item in value.items() if not (node and key == 'standing')}
    return value


def shape(answers, opaque=()):
    """What a set of answers looks like: {path: its JSON types}, and for an object the keys it always and sometimes has.

    `result.items[].from.key` is field `key` of field `from` of the items of `result.items`. Below an `opaque`
    path nothing is looked at (a Node's `content` is whatever the project wrote).
    """
    types, keys = {}, {}

    def walk(value, path):
        kind = json_type(value)
        types.setdefault(path, set()).add(kind)
        if path in opaque:
            return
        if kind == 'array':
            for item in value:
                walk(item, path + '[]')
        elif kind == 'object':
            always, ever = keys.setdefault(path, (set(value), set()))
            always.intersection_update(value)
            ever.update(value)
            for key, item in value.items():
                walk(item, f'{path}.{key}' if path else key)

    for answer in answers:
        walk(answer, '')
    found = {path or '(answer)': ' | '.join(sorted(kinds)) for path, kinds in types.items()}
    for path, (always, ever) in keys.items():
        found[f'{path or "(answer)"} always has'] = sorted(always)
        found[f'{path or "(answer)"} sometimes has'] = sorted(ever - always)
    return found


class ContractTests(ReviewCase):
    """One file says what the review routes answer, to the server and to the page: review-contract.json, beside the page's tests.

    This class holds the three routes of the read side (`ROUTES`); the session and defer routes of the same
    file are held the same way in tests/test_gui_review_sessions.py, which also checks that no route is left out.

    Here the real routes are held to its samples: the same fields, of the same JSON types, null where a sample
    is null, and no field more. The page's tests (review.test.mjs) build every answer of their stand-in server
    from the same samples, and a read of a field that no sample has fails there. So a field that is renamed,
    added, dropped or changes its type on one side fails on that side until the file says so, and then on the other.
    """
    maxDiff = None
    ROUTES = ('find', 'summary', 'edge')

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes = self.contract['routes']
        self.answers = {'find': [], 'summary': [], 'edge': [], 'error': []}

    def ask(self, *edges):
        """The summary, each view of the list, and the evidence of every row and of `edges`, from the served model."""
        find, edge = self.routes['find']['path'], self.routes['edge']['path']
        self.answers['summary'].append(self.get(self.routes['summary']['path']))
        rows = []
        for narrowing in ({}, {'view': 'rejected'}, {'view': 'deferred'}, {'view': 'batched'}, {'view': 'batched', 'limit': 0}):
            page = self.get(f'{find}?' + urlencode({'kind': 'suggested_edges', **narrowing}))
            self.answers['find'].append(page)
            rows += page['result']['items']
        for edge_id in [row['id'] for row in rows] + list(edges):
            self.answers['edge'].append(self.get(edge.replace('{id}', edge_id)))
        return rows

    def collect(self):
        """Answers of five small models that between them hold every case the samples show."""
        find, edge = self.routes['find']['path'], self.routes['edge']['path']
        # 1. Reverse pairs, a reason that is cut, lanes with nothing left, a Node with a summary; a server without a ledger.
        priority_fixture(self)
        self.edge('e_far', self.node('n_far', 'L5', summary='A Node with a summary'), ARC)
        self.edge('e_near', ARC, 'n_far')
        self.serve()
        self.ask('e_001')  # a confirmed Edge that no ChangeSet created
        self.answers['error'] += [self.get(f'{find}?kind=everything', 400), self.get(edge.replace('{id}', 'e_nope'), 404),
                                  self.get(self.routes['summary']['path'], 403, token=False),
                                  self.get(self.routes['summary']['path'], 405, method='POST')]
        # 2. A ChangeSet that cites a document part and a code file, and an operation that cites nothing; with a ledger.
        ReviewCase.setUp(self)
        bulk = self.cited_model()[0]
        self.serve(bulk=bulk)
        self.ask()
        # 3. A model that does not validate, and an Edge whose ChangeSet record says neither when it was applied nor why.
        ReviewCase.setUp(self)
        self.edge('e_self', UX, UX)
        self.edge('e_bare', UX, PRD)
        (self.project / 'changes/chg_bare.json').write_bytes(encode_json({
            'id': 'chg_bare', 'status': 'applied', 'createdAt': '2026-01-01T00:00:00Z',
            'operations': [{'id': 'op_bare', 'entity': 'edge', 'action': 'create', 'targetId': 'e_bare'}]}))
        self.serve()
        self.ask()
        # 4. Confirmed Edges that hold a cycle, and a ledger that was moved away after the server started.
        ReviewCase.setUp(self)
        bulk = self.sources()
        self.commit([self.link('op_plain', ARC, PRD)], 'prop_review_evidence')
        self.edge('e_loop', DOM, FEAT, status='confirmed')  # feat -> prd -> dom are confirmed in the fixture
        self.serve(bulk=bulk)
        self.ledger_path.rename(self.ledger_path.with_name('ledger.moved.json'))
        self.ask()
        # 5. A server with the review writes: two Edges in a prepared batch, one deferred with a note and one without.
        ReviewCase.setUp(self)
        priority_fixture(self)
        self.serve(edit=True)
        self.post('/api/review/sessions', {'decisions': [{'edgeId': 'e_x08', 'revision': 1, 'decision': 'confirm'},
                                                         {'edgeId': 'e_j00', 'revision': 1, 'decision': 'reopen'}]})
        self.post('/api/review/defers', {'items': [{'edgeId': 'e_z01', 'revision': 1, 'action': 'defer', 'note': 'ask the owner'},
                                                   {'edgeId': 'e_r01', 'revision': 1, 'action': 'defer'}]})
        rows = self.ask()
        self.assertEqual(sorted(row['id'] for row in rows if 'session' in row), ['e_j00', 'e_x08'])
        self.assertEqual(sorted(row['id'] for row in rows if 'defer' in row), ['e_r01', 'e_z01'])
        return self.answers

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers = self.collect()
        for name in self.ROUTES:
            route = self.routes[name]
            opaque = set(route.get('opaque', ()))
            self.assertEqual(shape(answers[name], opaque), shape(route['samples'].values(), opaque),
                             f'{route["path"]}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        self.assertEqual(shape(answers['error']), shape([self.contract['error']]))
        # The values a field can take, where the page has words or a rule for each.
        values = self.contract['values']
        rows = [row for page in answers['find'] for row in page['result']['items']]
        self.assertEqual({code for row in rows for code in row['why']}, set(values['why']))
        blocked = [answer['result']['prepareBlocked'] for answer in answers['summary']]
        self.assertEqual({found['reason'] for found in blocked if found}, set(values['prepareBlocked']))
        self.assertEqual({answer['result']['batchMax'] for answer in answers['summary']}, {values['batchMax']})
        self.assertEqual({(page['result']['kind'], page['result']['view']) for page in answers['find']},
                         {(kind, view) for kind in values['kinds'] for view in values['views']})
        self.assertLessEqual({row['type'] for row in rows}, set(values['edgeTypes']))

    def test_the_values_and_the_arguments_are_the_servers(self):
        values, arguments = self.contract['values'], self.routes['find']['arguments']
        self.assertEqual((values['kinds'], values['views'], values['edgeTypes']),
                         (list(gui_review.KINDS), list(gui_review.VIEWS), list(gui_review.EDGE_TYPES)))
        self.assertEqual({name: values[name] for name in ('page', 'batchMax', 'reasonChars', 'sectionLimit', 'unitLimit')},
                         {'page': gui_review.PAGE, 'batchMax': gui_review.REVIEW_BATCH_MAX, 'reasonChars': gui_review.REASON_CHARS,
                          'sectionLimit': gui_review.SECTION_LIMIT, 'unitLimit': gui_review.UNIT_LIMIT})
        self.assertEqual(sorted(arguments['accepted'] + arguments['refused']), sorted(gui_review.FIND_ARGS))
        # `reach` (P3) is given alone: never with the arguments `alone` names, which are the server's.
        self.assertEqual(arguments['alone'], {'reach': list(gui_review.REACH_ALONE)})
        priority_fixture(self)
        self.serve()
        find = self.routes['find']['path']
        every = {'kind': 'suggested_edges', 'view': 'queue', 'pair': 'L3-L1', 'type': 'depends_on', 'node': 'n_hub_a',
                 'limit': values['page'], 'offset': 0}
        self.assertEqual(sorted(every), sorted(set(arguments['accepted']) - set(arguments['alone'])))
        self.assertEqual(self.get(f'{find}?' + urlencode(every))['result']['total'], 1)
        self.get(f'{find}?' + urlencode({**every, 'limit': values['page'] + 1}), 400)
        for name in arguments['refused']:
            self.get(f'{find}?' + urlencode({**every, name: 'n_hub_a'}), 400)
        for name, others in arguments['alone'].items():
            alone = {key: value for key, value in every.items() if key not in others}
            self.assertEqual(self.get(f'{find}?' + urlencode({**alone, name: 'down.n_hub_a.n_hub_a'}))['result']['total'], 0)  # the target itself
            for other in others:
                self.get(f'{find}?' + urlencode({**alone, name: 'down.n_hub_a.n_hub_a', other: every[other]}), 400)
        for kind in values['kinds']:
            for view in values['views']:
                self.get(f'{find}?' + urlencode({'kind': kind, 'view': view}))
            for edge_type in values['edgeTypes']:
                self.get(f'{find}?' + urlencode({'kind': kind, 'type': edge_type}))


if __name__ == '__main__':
    unittest.main()
