"""Review queue: defers (POST /api/review/defers) and what the work folder takes out of the queue.

A defer is recorded only under the work folder, one file per request; the latest record of an (Edge ID,
revision) pair decides and a changed revision lifts it. The queue, the number on the tab and what is left
of a lane leave out deferred Edges and the Edges of batches that are open or need re-prepare; the views
`deferred` and `batched` list them in the order of the queue. The summary stays cheap: no impact search,
and a file of the work folder is read only when it is new or changed.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import test_gui_review
from test_gui_review import LAYER_ORDER, gain_by_definition
from test_gui_review_sessions import DEFERS, SESSIONS, SessionCase, decide
from inspan.gui import api as gui_api
from inspan.gui import review as gui_review
from inspan.gui import sessions as gui_sessions
from inspan.core.query import ModelQuery
from inspan.core.model_store import encode_json

QUEUE = test_gui_review.QueueOrderTests.EXPECTED  # the thirteen suggested Edges of the fixture in priority order
STAMP = '2026-11-10T01:30:00.000000Z'


def defer(edge_id, action='defer', revision=1, **more):
    return {'edgeId': edge_id, 'revision': revision, 'action': action, **more}


def stored(edge_id, action='defer', revision=1, note=None):
    """An item as the server writes it into a defers file: every field is there, the note too."""
    return {'edgeId': edge_id, 'revision': revision, 'action': action, 'note': note}


class DeferCase(SessionCase):
    def save(self, *items, status=200):
        answer = self.post(DEFERS, {'items': list(items)}, status)
        return answer['result'] if status == 200 else answer['error']

    def find(self, view='queue', **narrowing):
        return self.get('/api/find?' + urlencode({'kind': 'suggested_edges', 'view': view, **narrowing}))['result']

    def ids(self, view='queue', **narrowing):
        return [row['id'] for row in self.find(view, **narrowing)['items']]

    def record(self, name, recorded_at, *items):
        """A defers file as another process of the same user could put it there: of the shape the server writes."""
        folder = self.work / 'defers'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(encode_json({'schemaVersion': '0.0.1', 'recordedAt': recorded_at,
                                                 'items': [{'note': None, **item} for item in items]}))


class DeferTests(DeferCase):
    def test_a_request_is_saved_as_one_new_file_of_the_stated_shape(self):
        self.serve(edit=True)
        answer = self.post(DEFERS, {'items': [defer('e_z01', note='  ask the owner '), defer('e_r01'), defer('e_r02', 'undefer', note='')]})
        name = '20261110T013000000000Z-00000001.json'
        self.assertEqual(answer, {'result': {'file': name, 'recordedAt': STAMP, 'defer': 2, 'undefer': 1, 'inForce': [
            {'edgeId': 'e_z01', 'revision': 1, 'deferred': True}, {'edgeId': 'e_r01', 'revision': 1, 'deferred': True},
            {'edgeId': 'e_r02', 'revision': 1, 'deferred': False}]}, 'gui': {'edit': True, 'workDir': str(self.work)}})
        self.assertRegex(name, r'\A\d{8}T\d{12}Z-[0-9a-f]{8}\.json\Z')
        self.assertEqual(self.on_disk(), ['defers', f'defers/{name}'])
        first = (self.work / 'defers' / name).read_bytes()
        self.assertEqual(json.loads(first), {'schemaVersion': '0.0.1', 'recordedAt': STAMP, 'items': [
            {'edgeId': 'e_z01', 'revision': 1, 'action': 'defer', 'note': 'ask the owner'},
            {'edgeId': 'e_r01', 'revision': 1, 'action': 'defer', 'note': None},
            {'edgeId': 'e_r02', 'revision': 1, 'action': 'undefer', 'note': None}]})
        again = self.save(defer('e_z01', 'undefer'))
        self.assertEqual(again, {'file': '20261110T013001000000Z-00000002.json', 'recordedAt': '2026-11-10T01:30:01.000000Z',
                                 'defer': 0, 'undefer': 1, 'inForce': [{'edgeId': 'e_z01', 'revision': 1, 'deferred': False}]})
        self.assertEqual(self.on_disk(), ['defers', f'defers/{name}', f'defers/{again["file"]}'])
        self.assertEqual((self.work / 'defers' / name).read_bytes(), first)  # one file per request, never rewritten

    def test_a_deferred_edge_leaves_the_queue_and_is_listed_with_its_note_and_time(self):
        self.serve(edit=True)
        before = self.get('/api/review/summary')['result']
        plain = {row['id']: row for row in self.find()['items']}
        self.save(defer('e_x03', note='ask the owner'), defer('e_r02'))
        after = self.get('/api/review/summary')['result']
        self.assertEqual((after['total'], after['views']), (11, {'queue': 11, 'deferred': 2, 'batched': 0, 'rejected': 2}))
        self.assertEqual(self.ids(), [edge for edge in QUEUE if edge not in ('e_x03', 'e_r02')])
        rows = self.find('deferred')
        self.assertEqual(([row['id'] for row in rows['items']], rows['total'], rows['view']), (['e_x03', 'e_r02'], 2, 'deferred'))
        self.assertEqual([row['defer'] for row in rows['items']], [{'note': 'ask the owner', 'recordedAt': STAMP},
                                                                 {'note': None, 'recordedAt': STAMP}])
        for row in rows['items']:
            self.assertEqual(set(row) - set(plain[row['id']]), {'defer'})
            self.assertEqual((row['status'], row['revision'], row['gain'], row['reverse']),
                             (plain[row['id']]['status'], 1, plain[row['id']]['gain'], plain[row['id']]['reverse']))
        for view in ('queue', 'rejected', 'batched'):
            self.assertFalse([row for row in self.find(view)['items'] if 'defer' in row or 'session' in row], view)
        # A lane's "remaining" is what the queue still lists; its other numbers are the model's.
        lanes = lambda summary: {lane['id']: lane for lane in summary['lanes']}  # noqa: E731
        for name, lane in lanes(after).items():
            gone = {'L3-L1-depends_on': 1, 'L3-L1-related_to': 1}.get(name, 0)
            self.assertEqual(lane['remaining'], lanes(before)[name]['remaining'] - gone, name)
            self.assertEqual({key: lane[key] for key in ('suggested', 'confirmed', 'rejected', 'progress')},
                             {key: lanes(before)[name][key] for key in ('suggested', 'confirmed', 'rejected', 'progress')}, name)
        self.assertEqual((lanes(after)['L3-L1-related_to']['remaining'], lanes(after)['L3-L1-related_to']['suggested'],
                          lanes(after)['L3-L1-related_to']['place']), (0, 1, None))

    def test_the_latest_record_of_an_edge_and_revision_decides(self):
        self.serve(edit=True)
        deferred = lambda: self.ids('deferred')  # noqa: E731
        self.save(defer('e_z01', note='first'), defer('e_x03'))
        self.assertEqual(deferred(), ['e_z01', 'e_x03'])
        self.save(defer('e_z01', 'undefer'))
        self.assertEqual((deferred(), self.ids()[0]), (['e_x03'], 'e_z01'))
        self.save(defer('e_z01', note='second'))
        self.assertEqual([(row['id'], row['defer']['note'], row['defer']['recordedAt']) for row in self.find('deferred')['items']],
                         [('e_z01', 'second', '2026-11-10T01:30:02.000000Z'), ('e_x03', None, STAMP)])
        # Two records of the same moment: the file name decides, the later name last.
        later = '2026-11-10T02:00:00.000000Z'
        self.record('20261110T020000000000Z-bbbbbbbb.json', later, defer('e_z01', 'undefer'), defer('e_x08', note='by name'))
        self.record('20261110T020000000000Z-aaaaaaaa.json', later, defer('e_z01', note='loses'), defer('e_x08', 'undefer'))
        self.assertEqual(deferred(), ['e_x08', 'e_x03'])
        # The moment decides before the name: a record of an earlier moment in a file of a later name is the older one.
        self.record('20261110T030000000000Z-00000000.json', '2026-11-10T01:00:00.000000Z', defer('e_x08', 'undefer'), defer('e_z01'))
        self.assertEqual(deferred(), ['e_x08', 'e_x03'])
        # Inside one file the later item is the later record.
        self.record('20261110T040000000000Z-00000000.json', '2026-11-10T04:00:00.000000Z', defer('e_i01'), defer('e_i01', 'undefer'),
                    defer('e_c01', 'undefer'), defer('e_c01', note='last'))
        self.assertEqual(deferred(), ['e_c01', 'e_x08', 'e_x03'])

    def test_a_changed_revision_lifts_the_defer(self):
        self.serve(edit=True)
        self.save(defer('e_x03', note='waits'), defer('e_x08'))
        self.record('20261110T020000000000Z-aaaaaaaa.json', '2026-11-10T02:00:00.000000Z', defer('e_x02', revision=2, note='of revision 2'))
        self.assertEqual((self.ids('deferred'), self.views()['queue']), (['e_x08', 'e_x03'], 11))
        self.bump('e_x03', file='e_x00_holds_x03')
        self.assertEqual((self.ids('deferred'), self.views()), (['e_x08'], {'queue': 12, 'deferred': 1, 'batched': 0, 'rejected': 2}))
        queued = next(row for row in self.find()['items'] if row['id'] == 'e_x03')
        self.assertEqual((queued['revision'], 'defer' in queued), (2, False))
        # The record is of the pair: the one written for revision 2 of e_x02 is in force once the Edge has that revision.
        self.bump('e_x02', file='e_x99_holds_x02')
        self.assertEqual([(row['id'], row['revision'], row['defer']['note']) for row in self.find('deferred')['items']],
                         [('e_x08', 1, None), ('e_x02', 2, 'of revision 2')])
        # What the person saw is what is recorded: the old revision is refused, the new one is taken.
        blocked = self.save(defer('e_x03', 'undefer'), status=409)['blocked']
        self.assertEqual(blocked, [{'edgeId': 'e_x03', 'reason': 'revision', 'revision': 1, 'currentRevision': 2}])
        self.save(defer('e_x03', revision=2))
        self.assertEqual(self.ids('deferred'), ['e_x08', 'e_x02', 'e_x03'])

    def test_a_defer_of_an_edge_that_is_no_longer_suggested_is_not_in_force(self):
        self.serve(edit=True)
        self.save(defer('e_x03'))
        self.rewrite('model/edges/e_x00_holds_x03.json', lambda edge: edge.update(status='rejected'))  # the same revision, by hand
        self.assertEqual((self.ids('deferred'), 'e_x03' in self.ids('rejected')), ([], True))

    def test_every_blocked_item_comes_in_one_answer_and_no_file_is_written(self):
        self.serve(edit=True)
        held = self.prepare(decide('e_x08'))['id']
        self.save(defer('e_z01'))
        before, store = self.on_disk(), self.store()
        error = self.save(defer('e_nope'), defer('e_x03'), defer('e_x03', 'undefer'), defer('e_x02', revision=2), defer('e_001'),
                          defer('e_j00', 'undefer'), defer('e_x08', 'undefer'), defer('e_i01'), status=409)
        self.assertEqual((error['code'], error['message']), ('REVIEW_BLOCKED', '6 of 8 defers cannot be saved; nothing was written'))
        self.assertEqual(error['blocked'], [
            {'edgeId': 'e_nope', 'reason': 'missing'},
            {'edgeId': 'e_x03', 'reason': 'duplicate'},
            {'edgeId': 'e_x02', 'reason': 'revision', 'revision': 2, 'currentRevision': 1},
            {'edgeId': 'e_001', 'reason': 'status', 'action': 'defer', 'currentStatus': 'confirmed'},
            {'edgeId': 'e_j00', 'reason': 'status', 'action': 'undefer', 'currentStatus': 'rejected'},
            {'edgeId': 'e_x08', 'reason': 'overlap', 'sessionId': held, 'sessionState': 'open'}])
        self.assertIsNone(error['cycle'])
        self.assertEqual((self.on_disk(), self.store()), (before, store))
        self.assertEqual(self.ids('deferred'), ['e_z01'])
        self.save(defer('e_i01'))  # the one item that was not blocked, alone

    def test_a_request_holds_one_to_a_thousand_items_and_only_fields_of_the_stated_types(self):
        self.assertEqual(gui_sessions.DEFER_MAX, 1000)
        self.serve(edit=True)
        many = [defer(f'e_none_{number:04d}') for number in range(1001)]
        one = defer('e_x08')
        bodies = [{}, {'items': None}, {'items': {}}, {'items': 'e_x08'}, {'items': []}, {'items': many}, {'items': [one], 'decisions': []},
                  {'items': [one], 'supersedes': None}, {'items': [[one]]}, {'items': ['e_x08']}, {'items': [None]},
                  {'items': [{**one, 'decision': 'confirm'}]}, {'items': [{**one, 'recordedAt': STAMP}]}]
        for edge_id in (None, 7, '', 'ab', ['e_x08'], '../../etc/passwd', 'e_x08/../e_x02', 'e_x08\n', 'x' * 81, 'x' * 5000):
            bodies.append({'items': [{**one, 'edgeId': edge_id}]})
        for action in (None, 7, 'confirm', 'reject', 'reopen', 'Defer', ['defer'], ''):
            bodies.append({'items': [{**one, 'action': action}]})
        for revision in (None, 0, -1, '1', 1.5, True, 2 ** 53 + 1):
            bodies.append({'items': [{**one, 'revision': revision}]})
        for note in (7, ['a'], 'x' * 491):
            bodies.append({'items': [{**one, 'note': note}]})
        for body in bodies:
            status, data = self.request(DEFERS, method='POST', body=body)
            self.assertEqual((status, json.loads(data)['error']['code']), (400, 'INVALID_INPUT'), str(body)[:120])
        self.assertIsNone(self.on_disk())
        # A thousand items pass the count: these are refused for what they name, not for how many they are.
        error = self.save(*many[:1000], status=409)
        self.assertEqual((error['code'], len(error['blocked']), {item['reason'] for item in error['blocked']}),
                         ('REVIEW_BLOCKED', 1000, {'missing'}))
        self.assertIsNone(self.on_disk())
        self.assertEqual(self.save(defer('e_x08', note='x' * 490))['defer'], 1)

    def test_a_deferred_edge_can_go_into_a_batch_and_is_deferred_again_when_the_batch_is_abandoned(self):
        self.serve(edit=True)
        self.save(defer('e_x08', note='later'))
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 1, 'batched': 0, 'rejected': 2})
        first = self.prepare(decide('e_x08'))['id']
        self.assertEqual((self.views(), self.ids('deferred')), ({'queue': 12, 'deferred': 0, 'batched': 1, 'rejected': 2}, []))
        self.abandon(first)
        self.assertEqual(self.ids('deferred'), ['e_x08'])
        second = self.prepare(decide('e_x08'))['id']
        self.apply(second)
        self.changed()
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 0, 'batched': 0, 'rejected': 2})  # confirmed: in no view

    def test_a_defer_is_never_a_decision_of_a_batch(self):
        self.assertEqual((gui_sessions.BATCH_DECISIONS, gui_sessions.DEFER_ACTIONS), (('confirm', 'reject', 'reopen'), ('defer', 'undefer')))
        self.serve(edit=True)
        for decision in ('defer', 'undefer'):
            error = self.prepare(decide('e_x08', decision), status=400)
            self.assertEqual(error['code'], 'INVALID_INPUT')
            self.assertIn('/api/review/defers', error['message'])
        # Saving defers asks Core for nothing and makes no Proposal.
        with patch.object(gui_sessions, 'compile_proposal', side_effect=AssertionError('compile')), \
                patch.object(gui_sessions, 'prepare_apply', side_effect=AssertionError('prepare')):
            self.save(defer('e_x08'), defer('e_x02'))
        self.assertEqual(self.on_disk(), ['defers', 'defers/20261110T013000000000Z-00000001.json'])

    def test_files_another_process_put_there_are_read_and_files_of_another_shape_are_passed_over(self):
        self.serve(edit=True)
        self.assertEqual(self.views()['deferred'], 0)
        self.record('20261110T020000000000Z-aaaaaaaa.json', '2026-11-10T02:00:00.000000Z', defer('e_x08', note='from elsewhere'),
                    defer('e_gone_long_ago'), defer('e_x02', revision=7))
        self.assertEqual([(row['id'], row['defer']) for row in self.find('deferred')['items']],
                         [('e_x08', {'note': 'from elsewhere', 'recordedAt': '2026-11-10T02:00:00.000000Z'})])
        folder = self.work / 'defers'
        good = {'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T03:00:00.000000Z', 'items': [stored('e_x03')]}
        others = {'20261110T030000000000Z-00000001.json': b'{"schemaVersion": "0.0.1", "items": [',
                  '20261110T030000000000Z-00000002.json': encode_json([good]),
                  '20261110T030000000000Z-00000003.json': encode_json({**good, 'items': []}),
                  '20261110T030000000000Z-00000004.json': encode_json({**good, 'recordedAt': 7}),
                  '20261110T030000000000Z-00000005.json': encode_json({**good, 'items': [{**stored('e_x03'), 'action': 'confirm'}]}),
                  '20261110T030000000000Z-00000006.json': encode_json({**good, 'items': [{**stored('e_x03'), 'revision': '1'}]}),
                  '20261110T030000000000Z-00000007.json': encode_json({**good, 'items': {'e_x03': 'defer'}}),
                  '20261110T030000000000Z-00000008.json': b'\xff\xfe'}
        for name, data in others.items():
            (folder / name).write_bytes(data)
        (folder / '20261110T030000000000Z-00000009.json').mkdir()
        (folder / 'notes.txt').write_text('not a record', encoding='utf-8')  # a name the server never makes: not looked at
        (folder / 'e_x03.json').write_bytes(encode_json(good))
        self.assertEqual((self.ids('deferred'), self.sessions()['ignored']), (['e_x08'], 9))
        (folder / '20261110T030000000000Z-0000000a.json').write_bytes(encode_json(good))
        self.assertEqual(self.ids('deferred'), ['e_x08', 'e_x03'])
        (folder / '20261110T020000000000Z-aaaaaaaa.json').unlink()  # a record that is taken away is no longer in force
        self.assertEqual(self.ids('deferred'), ['e_x03'])


    def test_a_defers_file_that_lacks_a_field_or_holds_one_of_another_type_is_no_record(self):
        self.serve(edit=True)
        good = lambda: {'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T03:00:00.000000Z', 'items': [stored('e_x03', note='kept')]}  # noqa: E731
        odd = (None, True, 7, 1.5, 'x', [], {})
        taken = {'note': (None, 'x'), 'revision': (7,), 'edgeId': ('x',)}
        read = [key for key in good() if key != 'schemaVersion']  # the fields that are read
        wrong = [(f'without {key}', lambda document, key=key: document.pop(key)) for key in read]
        wrong += [(f'an item without {key}', lambda document, key=key: document['items'][0].pop(key)) for key in good()['items'][0]]
        wrong += [(f'{key}={value!r}', lambda document, key=key, value=value: document.update({key: value})) for key in read for value in odd]
        wrong += [(f'an item with {key}={value!r}', lambda document, key=key, value=value: document['items'][0].update({key: value}))
                  for key in good()['items'][0] for value in odd if value not in taken.get(key, ())]
        wrong += [('a time that is none', lambda document: document.update(recordedAt='2026-13-45T03:00:00.000000Z')),
                  ('a time without microseconds', lambda document: document.update(recordedAt='2026-11-10T03:00:00Z')),
                  ('a time of another zone', lambda document: document.update(recordedAt='2026-11-10T03:00:00.000000+09:00')),
                  ('no item', lambda document: document.update(items=[])),
                  ('an item that is no object', lambda document: document['items'].append('e_x08'))]
        folder = self.work / 'defers'
        folder.mkdir(parents=True)
        for number, (what, change) in enumerate(wrong, 1):
            document = good()
            change(document)
            self.assertIsNone(gui_sessions.defers_record(document), what)
            (folder / f'20261110T030000000000Z-{number:08x}.json').write_bytes(encode_json(document))
        self.assertEqual((self.ids('deferred'), self.sessions()['ignored'], self.views()['queue']), ([], len(wrong), 13))
        for path in ('/api/review/summary', '/api/find?kind=suggested_edges&view=deferred', SESSIONS, '/api/review/edges/e_x03'):
            self.get(path)
        self.assertEqual(self.save(defer('e_nope'), status=409)['code'], 'REVIEW_BLOCKED')
        # What is read is exactly what the server writes: a field more is left out, and such a file is a record.
        more = {**good(), 'kind': 'something', 'items': [{**stored('e_x03', note='kept'), 'more': 1}]}
        self.assertEqual(gui_sessions.defers_record(more), good())
        (folder / '20261110T030000000000Z-ffffffff.json').write_bytes(encode_json(more))
        self.assertEqual([(row['id'], row['defer']) for row in self.find('deferred')['items']],
                         [('e_x03', {'note': 'kept', 'recordedAt': '2026-11-10T03:00:00.000000Z'})])
        self.assertEqual(self.sessions()['ignored'], len(wrong))


class OrderTests(DeferCase):
    """The latest record decides, and the latest record is the one of the latest request, whatever the clock says."""

    def clock(self, *moments):
        """The server's clock answers with `moments` in turn (then with the last for ever)."""
        left = list(moments)
        return patch.object(gui_sessions, 'utc_now', lambda: left.pop(0) if len(left) > 1 else left[0])

    def test_a_request_after_the_clock_was_set_back_is_still_the_later_record(self):
        self.serve(edit=True)
        noon = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        with self.clock(noon, noon - timedelta(hours=1)):
            first = self.save(defer('e_z01', note='at noon'), defer('e_x03'))
            self.assertEqual(self.ids('deferred'), ['e_z01', 'e_x03'])
            second = self.save(defer('e_z01', 'undefer'))  # the clock now says eleven
            self.assertEqual((self.ids('deferred'), self.ids()[0]), (['e_x03'], 'e_z01'))
            third = self.save(defer('e_z01', note='again'))
        self.assertEqual([found['recordedAt'] for found in (first, second, third)],
                         ['2026-11-10T12:00:00.000000Z', '2026-11-10T12:00:00.000001Z', '2026-11-10T12:00:00.000002Z'])
        # The file name is made from the time the record carries, so the names sort as the requests came.
        self.assertEqual([found['file'][:22] for found in (first, second, third)],
                         ['20261110T120000000000Z', '20261110T120000000001Z', '20261110T120000000002Z'])
        self.assertEqual(sorted(path.name for path in (self.work / 'defers').iterdir()), [found['file'] for found in (first, second, third)])
        self.assertEqual(json.loads((self.work / 'defers' / second['file']).read_text(encoding='utf-8'))['recordedAt'], second['recordedAt'])
        self.assertEqual([(row['id'], row['defer']) for row in self.find('deferred')['items']],
                         [('e_z01', {'note': 'again', 'recordedAt': third['recordedAt']}),
                          ('e_x03', {'note': None, 'recordedAt': first['recordedAt']})])
        self.assertEqual(second['inForce'], [{'edgeId': 'e_z01', 'revision': 1, 'deferred': False}])

    def test_two_requests_of_the_same_microsecond_are_in_the_order_they_came(self):
        self.serve(edit=True)
        moment = datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)
        tokens = iter(('ffffffff', '00000000', '80000000'))  # the random part of the name would put the second file first
        with self.clock(moment), patch.object(gui_sessions, 'new_token', lambda: next(tokens)):
            first = self.save(defer('e_z01'))
            second = self.save(defer('e_z01', 'undefer'))
            self.assertEqual((self.ids('deferred'), second['inForce']), ([], [{'edgeId': 'e_z01', 'revision': 1, 'deferred': False}]))
            third = self.save(defer('e_z01'))
            self.assertEqual(self.ids('deferred'), ['e_z01'])
        self.assertEqual([found['file'] for found in (first, second, third)],
                         ['20261110T110000000000Z-ffffffff.json', '20261110T110000000001Z-00000000.json',
                          '20261110T110000000002Z-80000000.json'])

    def test_a_record_whose_time_lies_ahead_is_overtaken_by_the_next_request(self):
        self.serve(edit=True)
        ahead = '2026-11-10T02:30:00.000000Z'  # one hour after the server's clock
        self.record('20261110T023000000000Z-0badc0de.json', ahead, defer('e_z01', note='from a clock that was ahead'), defer('e_x03'))
        self.assertEqual(self.ids('deferred'), ['e_z01', 'e_x03'])
        saved = self.save(defer('e_z01', 'undefer'))
        self.assertEqual((saved['recordedAt'], saved['file'], saved['inForce']),
                         ('2026-11-10T02:30:00.000001Z', '20261110T023000000001Z-00000001.json',
                          [{'edgeId': 'e_z01', 'revision': 1, 'deferred': False}]))
        self.assertEqual((self.ids('deferred'), self.views()['deferred']), (['e_x03'], 1))
        # A record of an Edge the request does not name counts too: the new record is later than every record of the folder.
        other = self.save(defer('e_x08'))
        self.assertEqual(other['recordedAt'], '2026-11-10T02:30:00.000002Z')
        # A file that is no record sets no time.
        (self.work / 'defers' / '20991231T235959999999Z-0badc0de.json').write_bytes(b'{"schemaVersion": "0.0.1", "recordedAt": "2099-12-31T23:59:59.999999Z"}')
        self.assertEqual(self.save(defer('e_x08', 'undefer'))['recordedAt'], '2026-11-10T02:30:00.000003Z')

    def test_a_record_of_the_last_time_there_is_refuses_the_next_and_nothing_is_written(self):
        self.serve(edit=True)
        self.record('99991231T235959999999Z-0badc0de.json', '9999-12-31T23:59:59.999999Z', defer('e_z01'))
        before = self.on_disk()
        error = self.save(defer('e_z01', 'undefer'), status=500)
        self.assertEqual((error['code'], error['folder'], error['written'], self.on_disk()),
                         ('WORK_WRITE_FAILED', str(self.work / 'defers'), [], before))
        self.assertIn('9999-12-31T23:59:59.999999Z', error['message'])
        (self.work / 'defers' / '99991231T235959999999Z-0badc0de.json').unlink()
        self.assertEqual(self.save(defer('e_z01'))['recordedAt'], '2026-11-10T01:30:01.000000Z')  # the server's clock again

    def test_two_servers_on_one_work_folder_see_each_others_records_and_stay_in_order(self):
        self.serve(edit=True)
        other = gui_api.GuiContext(self.project, None, None, True)  # another server on the same project and work folder
        noon = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        with self.clock(noon):
            self.save(defer('e_z01'), defer('e_x03'))
        with self.clock(noon - timedelta(minutes=5)):  # the other server's clock is behind
            saved = gui_sessions.save_defers(other, {'items': [defer('e_z01', 'undefer')]})['result']
        self.assertEqual((saved['recordedAt'], self.ids('deferred')), ('2026-11-10T12:00:00.000001Z', ['e_x03']))
        held = gui_sessions.create_session(other, {'decisions': [decide('e_x03')]})['result']['id']
        self.assertEqual(self.save(defer('e_x03', 'undefer'), status=409)['blocked'],
                         [{'edgeId': 'e_x03', 'reason': 'overlap', 'sessionId': held, 'sessionState': 'open'}])
        self.assertEqual(self.abandon(held)['state'], 'abandoned')  # and one server abandons what the other prepared
        self.assertEqual(gui_sessions.session_payload(other, held)['result']['state'], 'abandoned')


class LimitTests(DeferCase):
    """The defers folder holds a stated number of record files; of each only what is in force is kept."""

    def test_a_full_defers_folder_refuses_one_more_record_and_says_what_to_do(self):
        self.serve(edit=True)
        self.assertEqual(gui_sessions.DEFER_FILES_MAX, 5000)
        with patch.object(gui_sessions, 'DEFER_FILES_MAX', 3):
            for edge in ('e_z01', 'e_x03'):
                self.save(defer(edge))
            # A file that is no record counts: it is listed on every request like the others.
            (self.work / 'defers' / '20261110T000000000000Z-0badc0de.json').write_bytes(b'{}')
            before = self.on_disk()
            error = self.save(defer('e_x08'), status=409)
            self.assertEqual({key: error[key] for key in ('code', 'folder', 'files', 'limit')},
                             {'code': 'DEFERS_FULL', 'folder': str(self.work / 'defers'), 'files': 3, 'limit': 3})
            self.assertIn(str(self.work / 'defers'), error['message'])
            self.assertIn('nothing was written', error['message'])
            # The folder is the reason, whatever the items are: a blocked item is not looked at.
            self.assertEqual(self.save(defer('e_nope'), status=409)['code'], 'DEFERS_FULL')
            self.assertEqual((self.on_disk(), self.ids('deferred')), (before, ['e_z01', 'e_x03']))
            # A batch needs no defers file, and the reads go on.
            self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')
            # The records are plain files. Removing one is seen by the next request: what it said is no longer said.
            (self.work / 'defers' / '20261110T013000000000Z-00000001.json').unlink()
            self.assertEqual(self.ids('deferred'), ['e_x03'])
            self.assertEqual(self.save(defer('e_x02'))['defer'], 1)
            self.assertEqual(self.save(defer('e_x09'), status=409)['code'], 'DEFERS_FULL')
        self.assertEqual(self.save(defer('e_x09'))['defer'], 1)

    def test_removing_the_oldest_files_first_never_brings_back_a_defer_that_was_undone(self):
        self.serve(edit=True)
        names = [self.save(*items)['file'] for items in (
            [defer('e_z01', note='first'), defer('e_x03')], [defer('e_z01', 'undefer')], [defer('e_x08')], [defer('e_x03', note='again')])]
        self.assertEqual(self.ids('deferred'), ['e_x08', 'e_x03'])
        folder = self.work / 'defers'
        (folder / names[0]).unlink()  # the oldest: every pair it names has a later record, so nothing changes
        self.assertEqual([(row['id'], row['defer']['note']) for row in self.find('deferred')['items']], [('e_x08', None), ('e_x03', 'again')])
        (folder / names[1]).unlink()  # an undefer whose defer is gone already
        self.assertEqual(self.ids('deferred'), ['e_x08', 'e_x03'])
        (folder / names[2]).unlink()  # the latest record of e_x08: its defer is no longer said, the Edge is in the queue again
        self.assertEqual((self.ids('deferred'), 'e_x08' in self.ids()), (['e_x03'], True))
        # Out of order it is another matter: without the undefer the older defer would be the latest record again.
        again = [self.save(*items)['file'] for items in ([defer('e_r01')], [defer('e_r01', 'undefer')])]
        (folder / again[1]).unlink()
        self.assertEqual(self.ids('deferred'), ['e_x03', 'e_r01'])

    def test_the_server_keeps_of_the_defers_files_only_what_is_in_force(self):
        self.serve(edit=True)
        for number in range(40):  # the same two Edges, deferred and taken back again and again, with long notes
            self.save(defer('e_z01', 'undefer' if number % 2 else 'defer', note='n' * 490), defer('e_x03', note=f'note {number}'))
        self.record('20261110T020000000000Z-aaaaaaaa.json', '2026-11-10T02:00:00.000000Z', defer('e_x08', revision=7, note='of a revision to come'))
        self.assertEqual(self.ids('deferred'), ['e_x03'])
        folder = self.server.app.ctx.work_folder
        self.assertEqual(len(folder.defers), 41)
        self.assertEqual(folder.latest, {
            ('e_z01', 1): ('2026-11-10T01:30:39.000000Z', '20261110T013039000000Z-00000028.json', 'undefer', None),
            ('e_x03', 1): ('2026-11-10T01:30:39.000000Z', '20261110T013039000000Z-00000028.json', 'defer', 'note 39'),
            ('e_x08', 7): ('2026-11-10T02:00:00.000000Z', '20261110T020000000000Z-aaaaaaaa.json', 'defer', 'of a revision to come')})
        self.assertEqual(folder.last, '2026-11-10T02:00:00.000000Z')
        # Nothing else of a file is held: per file its listing and its time.
        for key, moment in folder.defers.values():
            self.assertEqual((len(key), isinstance(moment, str)), (3, True))
        self.assertEqual(sum(len(repr(value)) for value in vars(folder).values() if isinstance(value, dict)) < 20000, True)


class QueueTests(DeferCase):
    """The queue is the suggested Edges minus the deferred ones minus those of batches that are open or need re-prepare."""

    def test_the_queue_the_badge_and_a_lanes_remaining_leave_out_held_and_deferred_edges(self):
        self.serve(edit=True)
        self.assertEqual((self.ids(), self.views()), (QUEUE, {'queue': 13, 'deferred': 0, 'batched': 0, 'rejected': 2}))
        session = self.prepare(decide('e_x08'), decide('e_i01', 'reject'), decide('e_j00', 'reopen'))['id']
        self.save(defer('e_x02'), defer('e_z01'))
        summary = self.get('/api/review/summary')['result']
        self.assertEqual((summary['total'], summary['views']), (9, {'queue': 9, 'deferred': 2, 'batched': 3, 'rejected': 1}))
        # The order is the queue's, counted among the rows that are left: n_hub_a lost its largest gain to the batch.
        left = ['e_c01', 'e_x09', 'e_x00', 'e_x03', 'e_b01', 'e_w01', 'e_j02', 'e_r01', 'e_r02']
        self.assertEqual(sorted(left), sorted(edge for edge in QUEUE if edge not in ('e_x08', 'e_i01', 'e_x02', 'e_z01')))
        queue = self.find()
        self.assertEqual(([row['id'] for row in queue['items']], queue['total']), (left, 9))
        # An Edge is in one view or in none; a held Edge is in `batched` whatever its status.
        views = {view: self.ids(view) for view in ('queue', 'deferred', 'batched', 'rejected')}
        self.assertEqual({view: sorted(ids) for view, ids in views.items() if view != 'queue'},
                         {'deferred': ['e_x02', 'e_z01'], 'batched': ['e_i01', 'e_j00', 'e_x08'], 'rejected': ['e_j01']})
        self.assertEqual(len({edge for ids in views.values() for edge in ids}), sum(map(len, views.values())))
        # What is left of a lane is its rows in the queue; lanes with nothing left have no place, the others count on.
        lanes = {lane['id']: lane for lane in summary['lanes']}
        self.assertEqual({name: lane['remaining'] for name, lane in lanes.items() if lane['remaining']},
                         {lane['id']: lane['rows'] for lane in queue['lanes']})
        self.assertEqual((lanes['L6-L0-depends_on']['remaining'], lanes['L6-L0-depends_on']['suggested'], lanes['L6-L0-depends_on']['place']),
                         (0, 1, None))
        self.assertEqual((lanes['L2-L1-implements']['remaining'], lanes['L2-L1-implements']['place']), (0, None))
        self.assertEqual((lanes['L3-L1-depends_on']['remaining'], lanes['L3-L1-depends_on']['suggested']), (3, 5))
        self.assertEqual([lane['place'] for lane in summary['lanes'] if lane['place']], list(range(1, len(queue['lanes']) + 1)))
        self.assertEqual(sum(lane['remaining'] for lane in summary['lanes']), summary['total'])
        # A batch that needs re-prepare still holds its Edges.
        self.bump('e_x08')
        self.assertEqual((self.card(session)['state'], self.views()), ('needs_re_prepare', {'queue': 9, 'deferred': 2, 'batched': 3, 'rejected': 1}))
        # Abandoned, it holds none: each Edge is back in the view its status gives it.
        self.abandon(session)
        self.assertEqual(self.views(), {'queue': 11, 'deferred': 2, 'batched': 0, 'rejected': 2})
        self.assertEqual(self.ids(), [edge for edge in QUEUE if edge not in ('e_x02', 'e_z01')])

    def test_the_edges_of_a_replaced_and_of_an_applied_batch_are_not_held(self):
        self.serve(edit=True)
        old = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        new = self.prepare(decide('e_x08'), supersedes=old)['id']
        self.assertEqual((self.ids('batched'), 'e_x02' in self.ids()), (['e_x08'], True))
        self.assertEqual(self.find('batched')['items'][0]['session'], {'id': new, 'state': 'open', 'decision': 'confirm'})
        self.apply(new)
        self.changed()
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 0, 'batched': 0, 'rejected': 2})

    def test_a_batched_row_carries_its_session_and_its_decision(self):
        self.serve(edit=True)
        plain = {row['id']: row for view in ('queue', 'rejected') for row in self.find(view)['items']}
        first = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        second = self.prepare(decide('e_j00', 'reopen'))['id']
        rows = self.find('batched')
        self.assertEqual((rows['view'], rows['total']), ('batched', 3))
        self.assertEqual({row['id']: (row['status'], row['session']) for row in rows['items']},
                         {'e_x08': ('suggested', {'id': first, 'state': 'open', 'decision': 'confirm'}),
                          'e_x02': ('suggested', {'id': first, 'state': 'open', 'decision': 'reject'}),
                          'e_j00': ('rejected', {'id': second, 'state': 'open', 'decision': 'reopen'})})
        for row in rows['items']:
            self.assertEqual(set(row) - set(plain[row['id']]), {'session'})
            same = ('revision', 'type', 'from', 'to', 'reason', 'gain', 'fillsEmpty', 'closesCycle', 'reverse', 'reverseOthers', 'hub', 'lane')
            self.assertEqual({key: row[key] for key in same}, {key: plain[row['id']][key] for key in same}, row['id'])
        self.bump('e_x02', file='e_x99_holds_x02')
        states = {row['id']: (row['session']['state'], row['revision']) for row in self.find('batched')['items']}
        self.assertEqual(states, {'e_x08': ('needs_re_prepare', 1), 'e_x02': ('needs_re_prepare', 2), 'e_j00': ('open', 1)})
        # Confirmed outside while the batch waits: still the batch's row, with the status the model has now.
        self.rewrite('model/edges/e_x08.json', lambda edge: edge.update(status='confirmed'))
        self.assertEqual({row['id']: row['status'] for row in self.find('batched')['items']}['e_x08'], 'confirmed')

    def sort_key(self, rows):
        """The seven sort keys of docs/gui.md (검토 큐 응답) from Core reads, the hub's gain counted among `rows` (the rows of one view)."""
        query = ModelQuery(self.project)
        gains = {row['id']: gain_by_definition(self.project, row['id'])[0] for row in rows}
        hub = {}
        for row in rows:
            hub[(row['lane'], row['hub'])] = max(hub.get((row['lane'], row['hub']), 0), gains[row['id']])

        def key(row):
            edge = query.get_edge(row['id'])
            source, target = query.get_node(edge['from'])['layer'], query.get_node(edge['to'])['layer']
            return (edge['type'] == 'related_to', LAYER_ORDER.index(target), LAYER_ORDER.index(source), edge['type'],
                    -hub[(row['lane'], row['hub'])], edge['to'], -gains[row['id']], edge['id'])
        return key

    def test_the_four_views_are_in_the_one_order_each_among_its_own_rows(self):
        self.serve(edit=True)
        self.assertEqual(self.ids(), QUEUE)
        batch = ['e_r02', 'e_x03', 'e_z01', 'e_x00', 'e_c01', 'e_x08', 'e_j01', 'e_j00']
        self.prepare(*(decide(edge, 'reopen' if edge.startswith('e_j') else 'reject') for edge in batch))
        self.save(*(defer(edge) for edge in ('e_r01', 'e_x09', 'e_x02', 'e_i01', 'e_b01')))
        expected = {'batched': ['e_z01', 'e_c01', 'e_x08', 'e_x03', 'e_x00', 'e_j00', 'e_j01', 'e_r02'],
                    'deferred': ['e_i01', 'e_x09', 'e_x02', 'e_b01', 'e_r01'],
                    'queue': ['e_w01', 'e_j02'], 'rejected': []}
        for view, ids in expected.items():
            rows = self.find(view)['items']
            self.assertEqual([row['id'] for row in rows], ids, view)
            self.assertEqual([row['id'] for row in sorted(sorted(rows, key=lambda row: row['id'], reverse=True), key=self.sort_key(rows))],
                             ids, view)
            for row in rows:
                group = [other for other in rows if (other['lane'], other['hub']) == (row['lane'], row['hub'])]
                self.assertEqual((row['hubGain'], row['hubRows'], row['gain']),
                                 (max(other['gain'] for other in group), len(group), gain_by_definition(self.project, row['id'])[0]), row['id'])
            lanes = self.find(view)['lanes']
            self.assertEqual({lane['id']: lane['rows'] for lane in lanes},
                             {name: sum(row['lane'] == name for row in rows) for name in {row['lane'] for row in rows}}, view)
        # The hub whose largest gain went into the batch (e_x08, 5) now stands by what is left of it among the deferred: 0.
        deferred = {row['id']: row for row in self.find('deferred')['items']}
        self.assertEqual((deferred['e_x02']['hubGain'], deferred['e_x02']['why'], deferred['e_x09']['hubGain']), (0, ['propagates'], 3))

    def test_narrowing_and_paging_work_in_every_view(self):
        self.serve(edit=True)
        self.prepare(*(decide(edge, 'reject') for edge in ('e_x08', 'e_x02', 'e_x03', 'e_z01', 'e_r02')))
        self.save(defer('e_x09'), defer('e_x00'), defer('e_c01'), defer('e_r01'))
        self.assertEqual(self.ids('batched', pair='L3-L1'), ['e_x08', 'e_x02', 'e_x03', 'e_r02'])
        self.assertEqual(self.ids('batched', pair='L3-L1', type='depends_on'), ['e_x08', 'e_x02', 'e_x03'])
        self.assertEqual(self.ids('batched', node='n_hub_z'), ['e_z01'])
        self.assertEqual(self.ids('deferred', type='depends_on'), ['e_x09', 'e_x00'])
        self.assertEqual(self.ids('deferred', node='n_hub_a'), ['e_c01', 'e_x09'])
        page = self.find('batched', limit=2, offset=1)
        self.assertEqual(([row['id'] for row in page['items']], page['total'], page['limit'], page['offset']), (['e_x08', 'e_x02'], 5, 2, 1))
        self.assertTrue(all('session' in row for row in page['items']))
        self.assertEqual(self.find('deferred', limit=0)['items'], [])

    def test_a_server_started_with_read_only_reads_the_same_records(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        self.save(defer('e_x02', note='later'))
        with_writes = (self.get('/api/review/summary')['result'], self.find('batched'), self.find('deferred'), self.sessions())
        self.start('--read-only')
        self.assertIs(self.get('/api/project')['gui']['edit'], False)
        self.assertEqual((self.get('/api/review/summary')['result'], self.find('batched'), self.find('deferred'), self.sessions()), with_writes)
        self.assertEqual(self.card(session)['state'], 'open')


class CostTests(DeferCase):
    """The summary is asked on every page load: no impact search, and the work folder costs a listing."""

    def test_the_summary_runs_no_impact_search_with_records_in_the_work_folder(self):
        self.serve(edit=True)
        self.prepare(decide('e_x08'), decide('e_j00', 'reopen'))
        self.save(defer('e_x02'))
        self.changed()
        self.server.app.ctx.review_index = gui_review.ReviewIndex()  # as a server that has computed nothing yet
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('an impact search for the summary')):
            first = self.get('/api/review/summary')
            self.save(defer('e_x03'))
            again = self.get('/api/review/summary')
            self.get(SESSIONS)
        self.assertEqual((first['result']['views'], again['result']['views']),
                         ({'queue': 11, 'deferred': 1, 'batched': 2, 'rejected': 1}, {'queue': 10, 'deferred': 2, 'batched': 2, 'rejected': 1}))

    def test_a_new_record_costs_the_lists_no_impact_search(self):
        self.serve(edit=True)
        before = {row['id']: row['gain'] for view in ('queue', 'rejected') for row in self.find(view)['items']}
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('the gains of a snapshot are computed once')):
            self.save(defer('e_x02'), defer('e_x09'))
            other = gui_api.GuiContext(self.project, None, None, True)
            self.assertEqual(self.ids('deferred'), ['e_x09', 'e_x02'])
            self.save(defer('e_x02', 'undefer'))
            rows = [row for view in ('queue', 'deferred', 'batched', 'rejected') for row in self.find(view)['items']]
        self.assertEqual({row['id']: row['gain'] for row in rows}, before)
        # A batch another server prepared moves the views of this one the same way.
        made = gui_sessions.create_session(other, {'decisions': [decide('e_x08')]})['result']['id']
        with patch.object(ModelQuery, 'impact', side_effect=AssertionError('the gains of a snapshot are computed once')):
            self.assertEqual((self.ids('batched'), self.find('batched')['items'][0]['session']['id'], self.ids()[3]), (['e_x08'], made, 'e_x00'))

    def test_a_file_of_the_work_folder_is_read_only_when_it_is_new_or_changed(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'))['id']
        second = self.prepare(decide('e_x02', 'reject'))['id']
        self.abandon(second)
        self.save(defer('e_x03'))
        self.server.app.ctx.work_folder = gui_sessions.WorkFolder(self.server.app.ctx)  # as a server that has read nothing yet
        read, real = [], gui_sessions._document

        def counting(path):
            read.append('/'.join(str(path).replace('\\', '/').split('/')[-2:]))
            return real(path)

        with patch.object(gui_sessions, '_document', counting):
            self.get('/api/review/summary')
            self.assertEqual(sorted(read), sorted([f'{first}/session.json', f'{second}/session.json', f'{second}/abandon.json',
                                                   'defers/20261110T013003000000Z-00000003.json']))
            del read[:]
            for path in ('/api/review/summary', SESSIONS, f'{SESSIONS}/{first}', '/api/find?kind=suggested_edges&view=batched',
                         '/api/find?kind=suggested_edges&view=deferred', '/api/review/edges/e_x08'):
                self.get(path)
            self.assertEqual(read, [])  # an unchanged folder is listed, not read
            self.abandon(first)
            self.save(defer('e_x09'))
            self.get('/api/review/summary')
            self.assertEqual(sorted(read), sorted([f'{first}/session.json', f'{first}/abandon.json',
                                                   'defers/20261110T013005000000Z-00000004.json']))
            del read[:]
            # A defers file that has another size: what it says now is what counts. Of a defers file only what
            # is in force is kept, so the others are read again with it (and no session file is).
            path = self.work / 'defers' / '20261110T013003000000Z-00000003.json'
            path.write_bytes(encode_json({'schemaVersion': '0.0.1', 'recordedAt': STAMP, 'items': [stored('e_x03'), stored('e_c01')]}))
            self.assertEqual(self.ids('deferred'), ['e_c01', 'e_x09', 'e_x03'])
            self.assertEqual(read, ['defers/20261110T013003000000Z-00000003.json', 'defers/20261110T013005000000Z-00000004.json'])
            del read[:]
            path.unlink()  # and so when one went
            self.assertEqual(self.ids('deferred'), ['e_x09'])
            self.assertEqual(read, ['defers/20261110T013005000000Z-00000004.json'])

    def test_the_views_are_split_again_only_when_the_model_or_the_work_folder_moved(self):
        self.serve(edit=True)
        self.prepare(decide('e_x08'))
        split, real = [], gui_review.ReviewIndex._split

        def counting(index, work):
            split.append(work.stamp)
            return real(index, work)

        with patch.object(gui_review.ReviewIndex, '_split', counting):
            for _ in range(3):
                self.get('/api/review/summary')
                self.find('batched')
            self.assertEqual(len(split), 1)  # once for the six answers
            self.save(defer('e_x02'))
            self.get('/api/review/summary')
            self.find('deferred')
            self.assertEqual(len(split), 2)
            self.bump('e_x03', file='e_x00_holds_x03')
            self.get('/api/review/summary')
            self.find()
            self.assertEqual(len(split), 3)


if __name__ == '__main__':
    unittest.main()
