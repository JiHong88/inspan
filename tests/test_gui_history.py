"""History in Focus (stage P4): ChangeSet Focus, its group route, the list `changes` and the search groups `change` and `edge`.

ChangeSet Focus shows what `inspan trace` and Core's HistoryQuery say of an entry: who approved it and how,
its requestHash, its execution state and attempts, what it reverts and what reverts it, its operations with
what each target is now, its warnings and the batch that expected it. Every entry of the store of
tests/gui_source_fixture.py is held to HistoryQuery here: a ChangeSet of a batch, a revert and the ChangeSet
it reverts, a rolled-back attempt, a journal-only entry, a failed record no journal holds, a ChangeSet that
needed no approval and a review ChangeSet with a `gui:` note. The list `changes` pages the whole history.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import shlex
from unittest.mock import patch

from test_gui_source import SourceCase, at_field, every_entry, run_cli
from inspan.gui import api as gui_api
from inspan.gui import focus as gui_focus
from inspan.gui import history as gui_history
from inspan.gui import search as gui_search
from inspan.core.query import ModelQuery, NotFoundError
from inspan.core.history import HistoryQuery


class ChangeFocusTests(SourceCase):
    def change(self, change_id):
        return gui_history.focus_change(self.ctx, change_id)['result']

    def test_changeset_focus_of_every_entry_is_what_the_history_and_trace_say(self):
        history = HistoryQuery(self.project)
        entries = every_entry(history)
        query = ModelQuery(self.project)
        self.assertEqual({item['source'] for item in entries}, {'changeset', 'journal', 'attempt'})
        self.assertEqual({item['executionStatus'] for item in entries}, {'committed', 'rolled_back', 'not_recorded'})
        self.assertEqual({item['approval']['status'] for item in entries}, {'approved', 'pending', 'not_required'})
        for item in entries:
            change_id = item['changeSetId']
            found = self.change(change_id)
            trace = history.trace(change_id, summary=True)
            self.assertEqual(found['target'], {'id': change_id, 'status': item['status'], 'source': item['source'], 'executionStatus': item['executionStatus'],
                                               'createdAt': item['createdAt'], 'appliedAt': item.get('appliedAt'), 'occurredAt': item['occurredAt']})
            self.assertEqual(found['approval'], {name: item['approval'].get(name) for name in ('status', 'approvedBy', 'approvedAt', 'approvedVia')}, change_id)
            runs = item['transactions']
            committed = [run['requestHash'] for run in runs if run['status'] == 'committed']
            self.assertEqual(found['requestHash'], committed[0] if committed else runs[0]['requestHash'] if runs else None, change_id)
            self.assertEqual(found['attempts']['total'], len(runs))
            self.assertEqual([(row['transactionId'], row['status'], row['requestHash']) for row in found['attempts']['rows']],
                             [(run['transactionId'], run['status'], run['requestHash']) for run in runs][:6])
            reverts = [link for link in trace['relatedChangeSets'] if link['type'] == 'reverts']
            self.assertEqual(found['reverts']['to'], next(({'id': link['to'], 'available': link['targetAvailable']} for link in reverts if link['from'] == change_id), None))
            self.assertEqual(found['reverts']['by'], [link['from'] for link in reverts if link['to'] == change_id and link['from'] != change_id])
            self.assertEqual(found['warnings'], {'total': len(trace['warnings']), 'rows': trace['warnings'][:6]})
            self.assertEqual(found['operations']['total'], len(item['operations']))
            groups = {}
            for op in item['operations']:
                groups.setdefault((op['entity'], op['action']), []).append(op['targetId'])
            self.assertEqual({(group['entity'], group['action']): group['total'] for group in found['operations']['groups']},
                             {key: len(ids) for key, ids in groups.items()}, change_id)
            for group in found['operations']['groups']:
                ids = groups[group['entity'], group['action']]
                self.assertEqual([row['id'] for row in group['rows']], ids[:6])
                for row, target in zip(group['rows'], ids):
                    readable = target in {'node': query.nodes, 'edge': query.edges, 'artifact': query.artifacts}.get(group['entity'], {})
                    self.assertEqual(row['readable'], readable, (change_id, target))
            self.assertEqual(found['impacts'], len(item['impactNodeIds']))
            self.assertEqual(found['cli'], self.ctx.cli('trace', change_id))
            self.assertEqual(found['cut'], None)

    def test_it_shows_the_approver_the_request_hash_the_execution_state_and_the_targets(self):
        made = self.made
        one = self.change(made['one'])
        self.assertEqual((one['approval']['status'], one['approval']['approvedBy']), ('approved', 'fixture reviewer'))
        self.assertRegex(one['requestHash'], '^[0-9a-f]{64}$')
        self.assertEqual(one['target']['executionStatus'], 'committed')
        node = next(group for group in one['operations']['groups'] if (group['entity'], group['action']) == ('node', 'create'))
        self.assertEqual({row['id']: row['node']['title'] for row in node['rows']}, {made['cited']: 'A cited Node that pays', made['plain']: 'A plain Node'},
                         'what each target is now')
        artifact = next(group for group in one['operations']['groups'] if group['entity'] == 'artifact')
        self.assertEqual(artifact['rows'][0]['file'], {'path': 'sources/src/cart.ts'})
        self.assertEqual(one['batch'], {'state': 'batch', 'id': 'b_one', 'batchState': 'reflected', 'cli': None})
        review = self.change(made['review'])
        edge = review['operations']['groups'][0]
        self.assertEqual((edge['entity'], edge['action'], edge['rows'][0]['edge']['type'], edge['rows'][0]['edge']['from']['id'], edge['rows'][0]['edge']['to']['id']),
                         ('edge', 'create', 'depends_on', made['cited'], 'n_ux_005'))
        self.assertEqual(review['batch']['state'], 'none', 'a ChangeSet no batch expected')
        crash = self.change(made['crash'])
        self.assertEqual((crash['target']['source'], crash['target']['executionStatus'], crash['attempts']['rows'][0]['status']), ('attempt', 'rolled_back', 'rolled_back'))
        self.assertEqual(crash['requestHash'], crash['attempts']['rows'][0]['requestHash'], 'the hash of its one attempt')
        self.assertFalse(crash['operations']['groups'][0]['rows'][0]['readable'], 'the Node it would have made is not in the model')
        journal = self.change(made['journal'])
        self.assertEqual((journal['target']['source'], journal['warnings']['total']), ('journal', 1))
        failed = self.change(made['failed'])
        self.assertEqual((failed['requestHash'], failed['attempts']['total'], failed['target']['executionStatus']), (None, 0, 'not_recorded'))
        self.assertEqual(failed['batch'], {'state': 'batch', 'id': 'b_fail', 'batchState': 'status_failed', 'cli': None})
        auto = self.change(made['auto_change'])
        self.assertEqual(auto['approval'], {'status': 'not_required', 'approvedBy': None, 'approvedAt': None, 'approvedVia': None})
        revert, reverted = self.change(made['revert']), self.change(made['rev_change'])
        self.assertEqual((revert['reverts']['to'], reverted['reverts']['by'], reverted['reverts']['byTotal']),
                         ({'id': made['rev_change'], 'available': True}, [made['revert']], 1))
        self.assertEqual(reverted['batch']['batchState'], 'reverted')
        with self.assertRaisesRegex(NotFoundError, 'unknown ChangeSet chg_nobody_here'):
            self.change('chg_nobody_here')

    def test_the_group_route_pages_every_row_of_one_group(self):
        made = self.made
        for change_id in (made['one'], made['crash'], made['review'], made['journal']):
            found = self.change(change_id)
            for group in [f'{group["entity"]}.{group["action"]}' for group in found['operations']['groups']] + ['attempts', 'warnings', 'view.update']:
                rows = self.every_group_row(lambda **arguments: gui_history.focus_change_group(self.ctx, change_id, **arguments), group=group)
                if group == 'attempts':
                    self.assertEqual(len(rows), found['attempts']['total'])
                elif group == 'warnings':
                    self.assertEqual(len(rows), found['warnings']['total'])
                else:
                    entity, action = group.split('.')
                    self.assertEqual(len(rows), sum(1 for group in found['operations']['groups'] if (group['entity'], group['action']) == (entity, action)
                                                    for _ in range(group['total'])), group)
        for group in (None, '', 'node', 'node.erase', 'nodes.create', 'attempt', '../warnings'):
            with self.assertRaises(ValueError, msg=group):
                gui_history.focus_change_group(self.ctx, made['one'], group)
        with self.assertRaises(NotFoundError):
            gui_history.focus_change_group(self.ctx, 'chg_nobody_here', 'attempts')

    def test_a_changeset_of_more_operation_groups_than_lines_carries_twenty_and_counts_them_all(self):
        made = self.made
        whole = self.change(made['one'])['operations']
        self.assertEqual((whole['groupsTotal'], len(whole['groups']), whole['more']), (2, 2, []))
        with patch.object(gui_history, 'GROUPS_MAX', 1):
            self.reread()
            found = self.change(made['one'])
        self.assertEqual((len(found['operations']['groups']), found['operations']['total'], found['operations']['groupsTotal']), (1, 3, 2))
        # server-defence-3: the group left out is named with its total, and the cut says how many groups were carried.
        self.assertEqual(found['operations']['more'], [{'entity': 'artifact', 'action': 'create', 'total': 1}])
        self.assertEqual(found['cut'], {'rows': gui_focus.GROUP_ROWS, 'chars': None, 'groups': 1})
        for left in found['operations']['more']:
            page = gui_history.focus_change_group(self.ctx, made['one'], f'{left["entity"]}.{left["action"]}')['result']
            self.assertEqual((page['total'], [row['id'] for row in page['rows']]), (left['total'], [made['file']]), 'the group route lists its rows')


class ChangesListTests(SourceCase):
    def test_the_lists_are_the_history_and_the_launcher_counts_the_default_one(self):
        history = HistoryQuery(self.project)
        entries = every_entry(history)
        every = self.every_row(kind='changes', every='true')
        self.assertEqual([row['id'] for row in every], [item['changeSetId'] for item in entries], "Core's order: newest first")
        self.assertEqual({row['why']['source'] for row in every}, {'changeset', 'journal', 'attempt'})
        records = self.every_row(kind='changes')
        self.assertEqual([row['id'] for row in records], [item['changeSetId'] for item in entries if item['source'] == 'changeset'])
        launcher = self.home(self.bulk)['launchers'][5]
        self.assertEqual((launcher['number'], launcher['opens'], launcher['ofOpens']), (len(records), {'kind': 'changes'}, None))
        self.assertEqual(launcher['number'], len(list((self.project / 'changes').glob('*.json'))))
        self.assertIsNone(self.list_of(kind='changes')['head']['cli'], '`log` prints the journal-only entry and the attempt too')
        found = self.list_of(kind='changes', every='true')
        self.assertEqual(at_field(run_cli(shlex.split(found['head']['cli'])[1:]), found['head']['field']), found['total'])
        for node_id in self.made['nodes']:
            rows = self.every_row(kind='changes', node=node_id)
            listed = every_entry(history, node_id=node_id)
            self.assertEqual([row['id'] for row in rows], [item['changeSetId'] for item in listed], node_id)
            self.assertEqual([row['why'] for row in rows], [{'kind': 'roles', 'roles': item['matches']} for item in listed], node_id)
        head = self.list_of(kind='changes', node=self.made['cited'])['head']
        self.assertEqual(head['subject'], {'kind': 'node', 'id': self.made['cited'], 'key': head['subject']['key'], 'title': 'A cited Node that pays', 'layer': 'L2'})
        gone = self.list_of(kind='changes', node='n_nobody_here')
        self.assertEqual((gone['total'], gone['head']['subject']), (0, None), 'a Node no entry names, as `log --node` lists none')

    def test_the_table_pages_the_whole_history_whatever_one_page_of_core_holds(self):
        whole = [row['id'] for row in self.every_row(kind='changes', every='true')]
        with patch.object(gui_history, 'STEP', 3):
            self.reread()
            self.assertEqual([row['id'] for row in self.every_row(kind='changes', every='true')], whole)
            self.assertEqual(self.list_of(kind='changes', node=self.made['cited'])['total'],
                             HistoryQuery(self.project).list_changes(node_id=self.made['cited'], limit=1)['total'])
        self.assertGreater(len(whole), 9)

    def test_the_table_keeps_the_entries_of_the_nodes_the_history_names_and_nothing_for_other_ids(self):
        # server-defence-5: a hundred distinct IDs no entry names (Nodes that do not exist) keep nothing in the table.
        self.assertGreater(self.list_of(kind='changes', node=self.made['cited'])['total'], 0)
        kept = dict(self.ctx.history_table.nodes)
        self.assertEqual(list(kept), [self.made['cited']])
        for number in range(100):
            self.assertEqual(self.list_of(kind='changes', node=f'n_nobody_{number:03d}')['total'], 0)
        self.assertEqual(self.ctx.history_table.nodes, kept)

    def test_a_row_is_the_entry_as_log_lists_it(self):
        entries = {item['changeSetId']: item for item in every_entry(HistoryQuery(self.project))}
        for row in self.every_row(kind='changes', every='true'):
            item = entries[row['id']]
            self.assertEqual((row['status'], row['source'], row['executionStatus'], row['createdAt'], row['appliedAt'], row['operations'], row['impacts']),
                             (item['status'], item['source'], item['executionStatus'], item['createdAt'], item.get('appliedAt'), len(item['operations']),
                              len(item['impactNodeIds'])))
            self.assertEqual(row['trigger']['entity'], item['trigger']['entity'])
            self.assertEqual(row['approval']['status'], item['approval']['status'])


class SearchTests(SourceCase):
    def change_of(self, change_id):
        return gui_history.focus_change(self.ctx, change_id)['result']

    def rows(self, text, kind):
        found = gui_api.search_payload(self.ctx, text, None, kind)['result']
        self.assertEqual([group['kind'] for group in found['groups']], [kind])
        return found['groups'][0]['rows']

    def test_changes_are_found_by_id_reason_approver_and_review_note_and_edges_by_reason(self):
        made = self.made
        self.assertEqual(self.rows(made['review'], 'change')[0]['id'], made['review'])
        self.assertEqual([row['id'] for row in self.rows('나중에 다시', 'change')], [made['review']], 'the gui:note of a review link')
        self.assertEqual({row['id'] for row in self.rows('reviewer', 'change')},
                         {item['changeSetId'] for item in every_entry(HistoryQuery(self.project))
                          if item['source'] == 'changeset' and item['approval'].get('approvedBy') == 'fixture reviewer'}, 'by approver: the records only')
        self.assertEqual([(row['kind'], row['from']['id'], row['to']['id']) for row in self.rows('Cited rests', 'edge')], [('edge', made['cited'], 'n_ux_005')])
        # server-defence-11: by its trigger reason alone (the Proposal's summary "Fixture prop_auto"; it has no approver).
        self.assertEqual([(row['id'], row['snippet']['field'], row['score']) for row in self.rows('prop_auto', 'change')],
                         [(made['auto_change'], 'reason', 3)], 'found and scored by the reason')
        self.assertIsNone(self.change_of(made['auto_change'])['approval']['approvedBy'])
        every = gui_api.search_payload(self.ctx, 'fixture')['result']
        self.assertEqual([group['kind'] for group in every['groups']], list(gui_search.KINDS))
        self.assertLessEqual(len(every['groups'][3]['rows']), gui_search.TOP['change'])
