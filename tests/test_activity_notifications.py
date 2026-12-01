"""Audit history is visible without becoming a person's unfinished work or a synthetic read receipt."""
import _paths  # noqa: F401
from copy import deepcopy
from pathlib import Path
import unittest

from test_ai_decides import AiDecidesJourney, AI, WHY
from inspan.core.ai_decisions import decision_feed, notification_priority, notification_summary, record_ack
from inspan.report.open_items import (CATEGORIES, activity_projection, fold_report, open_items, open_items_text,
                                      summary_report, summary_text)
from inspan.report.session_start import session_start, session_start_text


def decision(number, kind='impact_review', state='standing', **extra):
    item = {'decisionId': f'decision_{number}', 'kind': kind, 'state': state, 'decidedBy': 'ai:test',
            'decidedAt': f'2026-01-01T00:{number // 60:02}:{number % 60:02}Z', 'decision': 'no_change',
            'reason': 'The recorded check found no implementation change necessary.',
            'evidence': [{'reference': 'tests/check.py', 'description': 'Boundary assertions passed.'}],
            'subject': {}, 'owner': 'human', 'overrideArgv': [],
            'next': f'inspan decisions ack --through decision_{number} --by person',
            'details': 'inspan decisions --format text', **extra}
    item['notificationPriority'] = notification_priority(item)
    return item


def many_decisions():
    items = [decision(i, state='superseded' if i < 16 else 'standing') for i in range(61)]
    items += [decision(i, 'observation', 'superseded' if i < 78 else 'standing', decision='acknowledged')
              for i in range(61, 84)]
    items += [decision(i, 'registration', decision='applied') for i in range(84, 104)]
    items.append(decision(104, 'approval', important=True, scope='all', decision='approved',
                         reason='The requested eligibility minimum is now 120000.',
                         importantChanges=[{'key': 'DOM-001', 'path': '/content/minimum',
                                            'value': 100000, 'newValue': 120000}]))
    return items


def report_with(items, *, work=(), unchecked=()):
    categories = {name: {'status': 'off', 'items': []} for name in CATEGORIES}
    categories['decisions'] = {'status': 'checked', 'items': deepcopy(items),
                               'details': 'inspan open-items --category decisions --details'}
    for name, row in work:
        categories[name] = {'status': 'checked', 'items': [row]}
    for name in unchecked:
        categories[name] = {'status': 'not_checked', 'items': [], 'reason': 'HISTORY_UNAVAILABLE',
                            'message': 'The records could not be read.'}
    counts = {name: None if category['status'] == 'not_checked' else len(category['items'])
              for name, category in categories.items()}
    total = sum(n for n in counts.values() if n)
    owners = {owner: sum(row.get('owner') == owner for category in categories.values() for row in category['items'])
              for owner in ('human', 'ai')}
    activity, notifications = activity_projection(categories)
    return {'kind': 'open_items', 'status': 'open' if total else 'not_checked' if unchecked else 'clear',
            'categories': categories, 'counts': {**counts, 'total': total}, 'owners': owners,
            'activity': activity, 'notifications': notifications, 'scope': {'managed': False},
            'decider': 'ai', 'digest': 'synthetic-projection-fixture', 'itemKeys': []}


class NotificationProjectionTests(unittest.TestCase):
    def test_105_notifications_are_not_105_human_tasks_and_legacy_data_stays_complete(self):
        report = report_with(many_decisions())
        before = deepcopy(report)
        self.assertEqual((report['counts']['total'], report['owners']['human'], report['status']), (105, 105, 'open'))
        self.assertEqual(report['activity'], {'status': 'clear', 'total': 0, 'owners': {'human': 0, 'ai': 0}, 'notChecked': []})
        self.assertEqual(report['notifications']['total'], 105)
        self.assertEqual((report['notifications']['attention'], report['notifications']['routine']), (1, 104))
        self.assertEqual(report['notifications']['byState'], {'standing': 72, 'superseded': 33})
        folded = fold_report(report)
        self.assertEqual(len(folded['categories']['decisions']['items']), 105, 'raw JSON keeps the complete history')
        text = open_items_text(folded)
        self.assertTrue(text.startswith('Open items: 0\n'), text)
        self.assertNotIn('for you to decide 105', text)
        self.assertIn('AI notifications: 105 unread (1 attention, 104 routine; 33 superseded)', text)
        self.assertIn('100000 -> 120000', text)
        self.assertIn('The requested eligibility minimum', text)
        self.assertIn('evidence: tests/check.py', text)
        self.assertNotIn('  - decision_0 ', text)
        self.assertEqual(report, before, 'rendering never changes history or records a read receipt')

    def test_explicit_history_views_keep_superseded_rows_and_important_details(self):
        report = report_with(many_decisions())
        for options in ({'details': True}, {'categories': ['decisions']}):
            with self.subTest(options=options):
                text = open_items_text(fold_report(report, **options))
                self.assertIn('  - decision_0 ', text)
                self.assertIn('  - decision_103 ', text)
                self.assertIn('100000 -> 120000', text)
                self.assertIn('Boundary assertions passed.', text)

    def test_summary_keeps_legacy_fields_but_prioritizes_work_and_attention_in_its_display(self):
        report = report_with(many_decisions())
        summary = summary_report(report)
        self.assertEqual((summary['total'], summary['owners']), (105, {'human': 105, 'ai': 0}))
        self.assertEqual(len(summary['first']), 5, 'legacy first/more are unchanged')
        self.assertEqual(summary['more'], 100)
        self.assertEqual((summary['activityFirst'], summary['activityMore']), ([], 0))
        self.assertEqual([row['decisionId'] for row in summary['notificationItems']], ['decision_104'])
        self.assertEqual(summary['notificationMore'], 104)
        text = summary_text(summary)
        self.assertTrue(text.startswith('Open items: 0\n'), text)
        self.assertIn('100000 -> 120000', text)
        self.assertNotIn('  - decisions: decision_0 ', text)
        explicit = summary_report(report, categories=['decisions'])
        self.assertEqual(explicit['notificationItems'][0]['decisionId'], 'decision_104', 'attention is not buried by routine history')

    def test_real_human_work_and_summary_filters_are_distinct_from_notifications(self):
        task = {'path': 'config.json', 'entity': 'config', 'targetId': 'config', 'state': 'changed',
                'owner': 'human', 'next': 'inspan repair'}
        report = report_with(many_decisions(), work=[('edits', task)])
        self.assertEqual((report['activity']['total'], report['activity']['owners']['human']), (1, 1))
        human = summary_report(report, owner='human')
        self.assertEqual([row['category'] for row in human['activityFirst']], ['edits'])
        ai = summary_report(report, owner='ai')
        self.assertEqual(ai['activityFirst'], [])
        self.assertEqual(ai['notificationItems'], [])
        self.assertFalse(ai['notificationsShown'])
        self.assertNotIn('AI notifications:', summary_text(ai))
        scoped = summary_report(report, categories=['edits'])
        self.assertEqual(scoped['notificationItems'], [])
        self.assertNotIn('AI notifications:', summary_text(scoped))

    def test_unknown_checks_are_not_reported_as_clear_or_zero_notifications(self):
        for category in ('decisions', 'code'):
            with self.subTest(category=category):
                report = report_with([], unchecked=[category])
                self.assertEqual(report['activity']['status'], 'not_checked')
                self.assertIn(category, report['activity']['notChecked'])
                self.assertIn('Not checked: ' + category, summary_text(summary_report(report)))
                if category == 'decisions':
                    self.assertIsNone(report['notifications']['total'])
                    self.assertIsNone(report['notifications']['attention'])
                    self.assertIn('AI notifications: not checked', summary_text(summary_report(report)))

    def test_risky_and_unknown_events_stay_visible_even_when_superseded(self):
        cases = [decision(1, 'approval', state='superseded', important=True),
                 decision(2, 'erasure', irreversible=True, decision='approved'),
                 decision(3, 'observation', subject={'outsideCommits': ['abcdef']}),
                 decision(4, 'registration', counts={'config.update': {'user_explicit': 1}}),
                 decision(5, 'registration', counts={'node.delete': {'user_explicit': 1}}),
                 decision(6, 'impact_review', decision='needs_change'), decision(7, 'future_unknown_kind')]
        self.assertTrue(all(row['notificationPriority'] == 'attention' for row in cases))
        report = report_with(cases)
        self.assertEqual(report['notifications']['attention'], 7)
        self.assertIn('irreversible; no rollback is available', open_items_text(fold_report(report, details=True)))
        old = [decision(i, 'approval', state='superseded', important=True) for i in range(6)]
        current = decision(99, 'approval', important=True)
        summary = summary_report(report_with([*old, current]))
        self.assertEqual(summary['notificationItems'][0]['decisionId'], 'decision_99')
        self.assertTrue(any(row['state'] == 'superseded' for row in summary['notificationItems']))
        newest = summary_report(report_with([current, decision(100, 'approval', important=True)]))
        self.assertEqual(newest['notificationItems'][0]['decisionId'], 'decision_100')

    def test_design_report_keeps_notifications_separate_in_both_languages(self):
        from inspan.report.renderer import _open_items
        from inspan.report.text import TEXT
        report = report_with(many_decisions())
        for lang, heading in (('en', 'AI notifications'), ('ko', 'AI 알림')):
            with self.subTest(lang=lang):
                blocks = _open_items({'openItems': report}, {}, TEXT[lang])
                self.assertEqual(blocks[0], ('kv', [(TEXT[lang]['total'], 0)]))
                text = str(blocks)
                self.assertIn(heading, text)
                self.assertIn('104', text)
                self.assertIn('100000 → 120000', text)
                self.assertIn('tests/check.py', text)
                self.assertNotIn('decision_0 ', text)
                self.assertNotIn('inspan decisions ack', text)
                unknown = _open_items({'openItems': report_with([], unchecked=['decisions'])}, {}, TEXT[lang])
                self.assertIn(TEXT[lang]['notificationsNotChecked'], str(unknown))

    def test_attention_previews_are_bounded_and_explicit_details_keep_every_value(self):
        item = decision(1, 'approval', important=True,
                        importantChanges=[{'key': f'DOM-{i}', 'path': '/content/minimum', 'value': i,
                                           'newValue': i + 1} for i in range(6)],
                        evidence=[{'reference': f'path-{i}-' + 'x' * 300, 'description': f'Full evidence {i}'}
                                  for i in range(6)])
        report = report_with([item])
        text = summary_text(summary_report(report))
        self.assertIn('3 more important changes in the full record', text)
        self.assertIn('3 more evidence references in the full record', text)
        self.assertNotIn('DOM-5', text)
        self.assertNotIn('x' * 300, text)
        details = open_items_text(fold_report(report, details=True))
        self.assertIn('DOM-5', details)
        self.assertIn('x' * 300, details)
        self.assertIn('Full evidence 5', details)


class NotificationHistoryTests(AiDecidesJourney):
    def test_projection_and_context_do_not_acknowledge_or_change_recorded_decisions(self):
        self.decides('on')
        _, loosen = self.rule()
        self.change_args(self.proposal(loosen), '--ai-decide', AI, *WHY)
        before = {str(p.relative_to(self.store)): p.read_bytes() for p in Path(self.store).rglob('*')
                  if p.is_file() and 'cache' not in p.relative_to(self.store).parts}
        feed = decision_feed(self.store)
        report = open_items(self.store)
        bundle = session_start(self.store)
        self.assertEqual(bundle['activity'], report['activity'])
        self.assertEqual(bundle['notifications'], report['notifications'])
        self.assertIn('AI notifications:', session_start_text(bundle, summary=True))
        self.assertEqual(feed['unacknowledged'], report['notifications']['total'])
        for row in report['categories']['decisions']['items']:
            if row['notificationPriority'] == 'routine':
                self.assertNotIn('reason', row, 'routine previews do not duplicate the full audit history')
                self.assertNotIn('evidence', row)
                self.assertIn('inspan decisions', row['details'])
            else:
                self.assertIn('reason', row)
                self.assertIn('evidence', row)
        self.assertEqual(feed['items'], decision_feed(self.store)['items'])
        after = {str(p.relative_to(self.store)): p.read_bytes() for p in Path(self.store).rglob('*')
                 if p.is_file() and 'cache' not in p.relative_to(self.store).parts}
        self.assertEqual(before, after)
        record_ack(self.store, feed['items'][-1]['decisionId'], by='test-only-person', via='interactive_tty')
        self.assertEqual(open_items(self.store)['notifications']['total'], 0)
        self.assertEqual(decision_feed(self.store)['items'], feed['items'], 'an explicit receipt hides no audit history')


if __name__ == '__main__':
    unittest.main()
