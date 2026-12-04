"""Values marked important that were kept instead of changed (`.inspan/important-kept/`), and `inspan important`.

Core records the keep when `inspan change` stops on an important_change (once per entry and request); a session that
keeps a value before writing any Proposal records it with `inspan important keep`; the person's keep, or their
approved change, resolves it. `inspan decisions`, open-items `important`, the session-start bundle and `inspan log`
show the unresolved ones; `inspan important` lists every marked value with its events. Permanent erasure of the Node
deletes its records.

Journeys run the real CLI on a temporary loop-preset project (test_important.ImportantJourney). Approvals are
synthetic test-only records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import unittest

from test_ai_decides import AI, WHY
from test_important import WHY_MARK, ImportantJourney
from inspan.cli import apply as cli_apply
from inspan.core.erasure import prepare_erasure
from inspan.core.important_kept import FOLDER, choice_text
from inspan.core.model_store import read_snapshot
from inspan.core.query import ModelQuery

ASKED = 'Raise the export limit to 5000 rows (ticket T-10)'


class KeptJourney(ImportantJourney):
    def records(self):
        folder = self.store / FOLDER
        return [json.loads(path.read_text(encoding='utf-8')) for path in sorted(folder.glob('*.json'))] \
            if folder.is_dir() else []

    def stop(self, *args):
        path = self.proposal(self.update('At most 5000 rows'), externalRefs=['T-10'])
        return path, self.change_args(path, *args, code=cli_apply.CHANGE_APPROVAL)

    def important(self, *args):
        return json.loads(self.execute('important', *args).stdout)


class ChangeStopTests(KeptJourney):
    def test_a_change_that_stops_on_an_important_value_records_the_keep_once(self):
        path, stopped = self.stop()
        [record] = self.records()
        self.assertEqual(stopped['importantKept'], [record['id']])
        self.assertEqual({key: record[key] for key in ('nodeId', 'key', 'path', 'value', 'why', 'keptBy', 'keptByKind',
                                                       'recordedVia', 'requestedChange', 'requestedValue', 'refs',
                                                       'changeSetId')},
                         {'nodeId': self.limit, 'key': self.key(), 'path': '/content/description',
                          'value': 'At most 1000 rows', 'why': WHY_MARK, 'keptBy': 'session', 'keptByKind': 'session',
                          'recordedVia': 'change', 'requestedChange': 'removed', 'requestedValue': 'At most 5000 rows',
                          'refs': ['T-10'], 'changeSetId': stopped['changeSetId']})
        self.assertEqual(record['asked'], json.loads(Path(path).read_text(encoding='utf-8'))['summary'])
        self.assertEqual(record['prepared'], 'design/a1.prepared.json')
        # The same request again, and again under an AI's name: still one record (the same words, the same value).
        again = self.change_args(path, '--replace', code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(again['importantKept'], [record['id']])
        tried = self.change_args(path, '--replace', '--ai-decide', AI, *WHY, code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(tried['importantKept'], [record['id']])
        self.assertEqual(len(self.records()), 1)
        text = self.execute('change', path, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn('Recorded as kept, waiting for the person', text)
        self.assertIn(f'inspan important keep {self.key()} --path /content/description --by <name> --reason '
                      '<their words>', text)

    def test_the_person_sees_what_waits_for_them_everywhere(self):
        _, stopped = self.stop()
        [record] = self.records()
        choice = (f'{self.key()} /content/description: keep "At most 1000 rows" ("{WHY_MARK}") or change it to '
                  '"At most 5000 rows"')
        self.assertEqual(choice_text(record), choice)
        feed = json.loads(self.execute('decisions').stdout)
        [row] = feed['importantKept']['values']
        self.assertEqual((feed['importantKept']['unresolved'], row['choice'], row['keptIds']), (1, choice, [record['id']]))
        self.assertEqual(row['keepArgv'][-4:], ['--by', '<name>', '--reason', '<their words>'])
        self.assertEqual(row['personArgv'][:3], ['inspan', 'approve', 'design/a1.prepared.json'])
        self.assertEqual(row['applyArgv'][:3], ['inspan', 'apply', 'design/a1.prepared.json'])
        text = self.execute('decisions', '--format', 'text').stdout
        self.assertTrue(text.startswith("Important values kept, waiting for the person's decision: 1"))
        self.assertIn('asked: Synthetic AI decision change 1', text)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [item] = report['categories']['important']['items']
        self.assertEqual((item['owner'], item['kind'], item['choice']), ('human', 'kept', choice))
        self.assertIn('important keep', item['next'])
        self.assertEqual(list(report['categories'])[0], 'important')
        summary = json.loads(self.execute('open-items', '--summary', '--format', 'json').stdout)
        self.assertEqual(summary['first'][0]['category'], 'important')
        self.assertIn("Values marked important that were kept", self.execute('open-items').stdout)
        bundle = json.loads(self.execute('context', '--format', 'json').stdout)
        self.assertEqual((bundle['importantKept']['unresolved'], bundle['importantKept']['recent'][0]['choice']),
                         (1, choice))
        self.assertIn("Important values kept, waiting for the person's decision: 1", self.execute('context').stdout)
        log = json.loads(self.execute('log', '--node', self.key()).stdout)
        self.assertEqual([(entry['id'], entry['state']) for entry in log['importantKept']], [(record['id'], 'unresolved')])
        view = self.important('--unresolved')
        [value] = view['items']
        self.assertEqual((value['key'], value['path'], value['unresolvedKept']), (self.key(), '/content/description', 1))
        self.assertEqual([event['event'] for event in value['events']], ['marked', 'kept'])
        self.assertIsNotNone(value['marked'])
        self.assertIn('Waiting for the person', self.execute('important', '--format', 'text').stdout)

    def test_the_persons_keep_resolves_it(self):
        self.stop()
        [kept] = self.records()
        argv = ['important', 'keep', self.key(), '--path', '/content/description', '--by', 'test-only-synthetic-human',
                '--reason', 'Keep 1000 rows', '--format', 'json']
        result = json.loads(self.execute(*argv).stdout)
        self.assertEqual((result['status'], result['record']['keptByKind'], result['record']['state']),
                         ('recorded', 'person', 'resolved'))
        self.assertFalse(result['record']['terminal'])
        self.assertEqual(json.loads(self.execute(*argv).stdout)['status'], 'already_recorded')
        self.assertEqual(len(self.records()), 2)
        [first] = [entry for entry in json.loads(self.execute('log').stdout)['importantKept'] if entry['id'] == kept['id']]
        self.assertEqual((first['state'], first['resolution']['outcome']), ('resolved', 'kept_by_person'))
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(report['categories']['important']['status'], 'off')
        self.assertEqual(json.loads(self.execute('decisions').stdout)['importantKept']['unresolved'], 0)
        events = [event['event'] for event in self.important('--node', self.key())['items'][0]['events']]
        self.assertEqual(events, ['marked', 'kept', 'kept_by_person'])

    def test_the_persons_approved_change_resolves_it(self):
        _, stopped = self.stop()
        prepared_path = stopped['files']['prepared']
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        approval = self.save('person.approval.json', self.person(prepared))
        applied = json.loads(self.execute('apply', prepared_path, '--approval', approval).stdout)
        [entry] = json.loads(self.execute('log', '--node', self.key()).stdout)['importantKept']
        self.assertEqual((entry['state'], entry['resolution']['outcome'], entry['resolution']['changeSetId']),
                         ('resolved', 'removed', applied['changeSetId']))
        self.assertEqual(entry['resolution']['approvedBy'], 'test-only-synthetic-human')
        # The entry stays on the Node while its value no longer holds there (only the value was changed).
        [value] = self.important('--node', self.key())['items']
        self.assertEqual((value['holds'], value['unresolvedKept']), (False, 0))
        self.assertEqual([event['event'] for event in value['events']], ['marked', 'kept', 'removed'])
        self.assertEqual(self.important('--unresolved')['items'], [])

    @staticmethod
    def person(prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-synthetic-human',
                'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'interactive_tty'}


class EntryIdentityTests(KeptJourney):
    """An entry is (Node, path, value): one entry per array element; the person's line names the newest request."""

    def regions(self):
        marks = [{'path': '/content/acceptanceCriteria', 'value': value, 'why': f'Keep {value} as decided'}
                 for value in ('EU', 'US')]
        node = self.created(self.node('regions', 'L6', 'feature_specification', 'Shipping regions',
                                      description='Ship to the listed regions', acceptanceCriteria=['EU', 'US'],
                                      **{'x-important': marks}))['tmp:regions']
        return node, ModelQuery(self.store).nodes[node]['key']

    def drop_us(self, node):
        revision = ModelQuery(self.store).nodes[node]['revision']
        return self.proposal({'opId': 'op_regions', 'action': 'update_node', 'nodeId': node,
                              'expectedRevision': revision, 'basis': 'user_explicit', 'reason': 'Drop US',
                              'changes': [{'op': 'replace', 'path': '/content/acceptanceCriteria', 'value': ['EU']}]})

    def test_an_array_element_is_kept_and_resolved_by_its_own_value(self):
        node, key = self.regions()
        stopped = self.change_args(self.drop_us(node), code=cli_apply.CHANGE_APPROVAL)
        [record] = self.records()
        self.assertEqual((record['value'], record['why']), ('US', 'Keep US as decided'))
        keep = ['inspan', 'important', 'keep', key, '--path', '/content/acceptanceCriteria', '--value', '"US"', '--by',
                '<name>', '--reason', '<their words>']
        self.assertEqual(stopped['importantKeepArgv'], [keep])
        [row] = json.loads(self.execute('decisions').stdout)['importantKept']['values']
        self.assertEqual((row['value'], row['keepArgv']), ('US', keep))
        self.assertIn('keep "US"', row['choice'])
        base = ['important', 'keep', key, '--path', '/content/acceptanceCriteria', '--by', 'test-only-synthetic-human',
                '--reason', 'Keep it', '--format', 'json']
        self.assertEqual(self.error(*base), 'INVALID_INPUT')  # two entries share the path: --value names one
        self.assertEqual(json.loads(self.execute(*base, '--value', 'EU').stdout)['record']['value'], 'EU')
        self.assertEqual(json.loads(self.execute('decisions').stdout)['importantKept']['unresolved'], 1,
                         "keeping EU does not resolve the decision about US")
        self.execute(*base, '--value', '"US"')
        self.assertEqual(json.loads(self.execute('decisions').stdout)['importantKept']['unresolved'], 0)
        [value] = [item for item in self.important('--node', key)['items'] if item['value'] == 'US']
        self.assertEqual([event['event'] for event in value['events']], ['marked', 'kept', 'kept_by_person'])

    def test_a_revised_request_points_the_person_at_the_newest_one(self):
        self.stop()
        second = self.proposal(self.update('At most 4000 rows', 'op_limit_2'))
        self.change_args(second, code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(len(self.records()), 2)
        [row] = json.loads(self.execute('decisions').stdout)['importantKept']['values']
        self.assertEqual((len(row['keptIds']), row['personArgv'][2]), (2, 'design/a2.prepared.json'))
        self.assertIn('change it to "At most 4000 rows"', row['choice'])
        # A prepared file overwritten by another request no longer carries the person's line for this record.
        prepared = Path(self.directory / 'design/a2.prepared.json')
        data = json.loads(prepared.read_text(encoding='utf-8'))
        data['approvalRequirement']['importantChanges'][0]['newValue'] = 'At most 9000 rows'
        prepared.write_text(json.dumps(data), encoding='utf-8')
        [row] = json.loads(self.execute('decisions').stdout)['importantKept']['values']
        self.assertNotIn('personArgv', row)
        self.assertIn('changeHow', row)

    def test_the_persons_same_words_after_a_newer_stop_resolve_it(self):
        self.stop()
        argv = ['important', 'keep', self.key(), '--path', '/content/description', '--by', 'test-only-synthetic-human',
                '--reason', 'Keep 1000 rows', '--format', 'json']
        self.assertEqual(json.loads(self.execute(*argv).stdout)['status'], 'recorded')
        self.change_args(self.proposal(self.update('At most 6000 rows', 'op_limit_3')), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(json.loads(self.execute('decisions').stdout)['importantKept']['unresolved'], 1)
        self.assertEqual(json.loads(self.execute(*argv).stdout)['status'], 'recorded')
        self.assertEqual(json.loads(self.execute('decisions').stdout)['importantKept']['unresolved'], 0)
        self.assertEqual(json.loads(self.execute(*argv).stdout)['status'], 'already_recorded')

    def test_a_keep_recorded_without_a_terminal_says_so(self):
        self.stop()
        self.execute('important', 'keep', self.key(), '--path', '/content/description', '--by', 'test-only-synthetic-human',
                     '--reason', 'Keep 1000 rows')
        log = json.loads(self.execute('log', '--node', self.key()).stdout)['importantKept']
        person = next(entry for entry in log if entry['keptByKind'] == 'person')
        kept = next(entry for entry in log if entry['keptByKind'] != 'person')
        self.assertIs(person['terminal'], False)
        self.assertIs(kept['resolution']['terminal'], False)
        self.assertIn('kept_by_person by test-only-synthetic-human, recorded without a terminal',
                      self.execute('important', '--format', 'text').stdout)

    def test_an_unreadable_record_leaves_the_log_and_the_decisions(self):
        self.stop()
        (self.store / FOLDER / ('ik_' + '0' * 32 + '.json')).write_text('{}', encoding='utf-8')
        log = json.loads(self.execute('log').stdout)
        self.assertEqual(log['importantKeptError']['code'], 'INVALID_IMPORTANT_KEPT')
        self.assertTrue(log['items'])
        feed = json.loads(self.execute('decisions').stdout)
        self.assertEqual((feed['importantKept']['error']['code'], feed['importantKept']['unresolved']),
                         ('INVALID_IMPORTANT_KEPT', None))
        self.assertIn('Important values kept: not read', self.execute('decisions', '--format', 'text').stdout)


class KeepCommandTests(KeptJourney):
    def test_a_session_records_a_keep_before_any_proposal(self):
        self.assertEqual(self.decides('on')['status'], 'applied')
        argv = ['important', 'keep', self.key(), '--path', '/content/description', '--ai', 'claude', '--asked', ASKED,
                '--reason', 'Marked important on t04; only the person changes it', '--ref', 'T-10',
                '--requested', '"At most 5000 rows"']
        # Text by default: the record in one line, then the person's keep line while it waits.
        default = self.execute(*argv).stdout
        self.assertTrue(default.startswith('important keep: recorded '), default)
        self.assertEqual(len(default.splitlines()), 2, default)
        result = json.loads(self.execute(*argv, '--format', 'json').stdout)
        record = result['record']
        self.assertTrue(default.startswith(f"important keep: recorded {record['id']}: "), default)
        self.assertEqual((result['status'], record['keptBy'], record['keptByKind'], record['recordedVia'],
                          record['requestedValue'], record['refs'], record['state']),
                         ('already_recorded', 'ai:claude', 'ai', 'command', 'At most 5000 rows', ['T-10'], 'unresolved'))
        self.assertEqual(record['waiting']['changeHow'][:20], "on the person's yes,")
        self.assertNotIn('personArgv', record['waiting'])
        # --format text|json as the read commands take it, after keep or before it.
        text = self.execute(*argv, '--format', 'text').stdout
        self.assertTrue(text.startswith(f"important keep: already_recorded {record['id']}: "), text)
        self.assertIn('kept by ai:claude (unresolved)', text)
        self.assertIn('the person decides; to keep it, with their name and words:', text)
        self.assertEqual(self.execute('important', '--format', 'text', *argv[1:]).stdout, text)
        self.assertEqual(json.loads(self.execute(*argv, '--format', 'json').stdout)['status'], 'already_recorded')
        self.assertEqual(len(self.records()), 1)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [item] = report['categories']['important']['items']
        self.assertEqual(item['owner'], 'human', 'the person decides it under the AI decider too')
        self.assertNotIn('aiDecision', item)

    def test_refusals_write_nothing(self):
        before = read_snapshot(self.store)
        base = ['important', 'keep', self.key(), '--reason', 'kept']
        self.assertEqual(self.error(*base, '--path', '/content/states', '--asked', ASKED), 'NOT_IMPORTANT')
        self.assertEqual(self.error(*base, '--path', '/content/description'), 'INVALID_INPUT')  # no --asked
        self.assertEqual(self.error(*base, '--path', '/content/description', '--by', 'ai:claude'), 'INVALID_INPUT')
        self.assertEqual(self.error(*base, '--path', '/content/description', '--asked', ASKED, '--ref', 'two words'),
                         'INVALID_INPUT')
        self.assertEqual(self.error('important', 'keep', 'n_missing_node', '--path', '/content/description', '--asked', ASKED,
                                    '--reason', 'kept'), 'INVALID_INPUT')  # no such Node
        self.execute('important', 'keep', self.key(), '--path', '/content/description', '--by', 'x', code=64)
        self.assertEqual(self.records(), [])
        self.assertEqual(read_snapshot(self.store), before)

    def test_erasure_deletes_the_records_of_the_node(self):
        self.execute('important', 'keep', self.key(), '--path', '/content/description', '--asked', ASKED, '--reason',
                     'kept')
        [record] = self.records()
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        stopped = self.change_args(self.proposal({'opId': 'op_drop', 'action': 'delete_node', 'nodeId': self.limit,
                                                  'expectedRevision': revision, 'basis': 'user_explicit',
                                                  'reason': 'Drop the export'}), code=cli_apply.CHANGE_APPROVAL)
        prepared = json.loads(Path(stopped['files']['prepared']).read_text(encoding='utf-8'))
        approval = self.save('person.approval.json', ChangeStopTests.person(prepared))
        self.execute('apply', stopped['files']['prepared'], '--approval', approval)
        request = prepare_erasure(self.store, self.limit)
        deleted = {item['path'] for item in request['files'] if item['afterHash'] is None}
        self.assertIn(f'{FOLDER}/{record["id"]}.json', deleted)


if __name__ == '__main__':
    unittest.main()
