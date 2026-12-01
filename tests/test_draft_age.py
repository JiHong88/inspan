"""Draft deadlines use committed history, including reopened and restored spans."""
import _paths  # noqa: F401
from copy import deepcopy
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from inspan.core.draft_age import draft_rows, draft_spans, ever_confirmed, unsettled_slots


def node(nid='n_example', **extra):
    return {'id': nid, 'key': nid, 'layer': 'L2', 'type': 'feature', 'title': 'Example',
            'revision': 1, 'lifecycle': 'draft', 'content': {}, **extra}


def event(number, action=None, nid='n_example', **extra):
    operation = {'entity': 'node', 'action': action, 'targetId': nid, **extra} if action else None
    return {'changeSetId': f'chg_{number:04}', 'committedAt': str(number),
            'record': {'operations': [operation] if operation else []}}


class History:
    def __init__(self, *events, sides=None):
        self.events = list(events)
        self.sides = sides or {}
        self.reads = 0

    def committed_changes(self):
        return list(reversed(self.events))

    def node_sides(self, cs, ids):
        self.reads += 1
        return {nid: self.sides[(cs, nid)] for nid in ids if (cs, nid) in self.sides}


class DraftAgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def query(self, nodes=None, **settings):
        return SimpleNamespace(nodes={n['id']: n for n in (nodes or [node()])}, artifacts={},
                               config={'approval': {'defaultMode': 'balanced', 'drafts': settings}})

    def row(self, history, query=None):
        return draft_rows(self.root, query or self.query(), history)['items'][0]

    def test_age_counts_commits_and_grace_boundary(self):
        history = History(event(0, 'create'), *(event(i) for i in range(1, 21)))
        self.assertEqual((self.row(history)['state'], self.row(history)['ageChangeSets']), ('fresh', 20))
        history.events.append(event(21))
        self.assertEqual(self.row(history)['state'], 'due')
        self.assertEqual(history.reads, 0)

    def test_legacy_node_without_history_is_due(self):
        row = self.row(History())
        self.assertEqual((row['state'], row['ageUnknown']), ('due', 'no_history'))

    def test_reopened_span_carries_age_within_grace(self):
        history = History(event(0, 'create'), event(1, 'transition', transition={'to': 'review'}),
                          event(2, 'transition', transition={'to': 'draft'}))
        row = self.row(history)
        self.assertEqual(row['enteredDraft']['changeSetId'], 'chg_0000')
        self.assertEqual(row['lastEntered'], 'chg_0002')
        self.assertEqual(row['reopenedFrom'], {'changeSetId': 'chg_0001', 'to': 'review'})
        self.assertTrue(ever_confirmed(history, 'n_example'))

    def test_late_reopen_resets_age_but_rollback_keeps_it(self):
        history = History(event(0, 'create'), event(1, 'transition', transition={'to': 'review'}),
                          *(event(i) for i in range(2, 24)), event(24, 'transition', transition={'to': 'draft'}))
        self.assertEqual(self.row(history)['enteredDraft']['changeSetId'], 'chg_0024')
        history.events[-1] = event(24, 'restore')
        history.events[-1]['record']['reverts'] = 'chg_0001'
        history.sides[('chg_0024', 'n_example')] = (node(lifecycle='review'), node())
        self.assertEqual(self.row(history)['enteredDraft']['changeSetId'], 'chg_0000')

    def test_semantic_update_reopens_confirmed_node_and_journal_facts_are_cached(self):
        history = History(event(0, 'create'), event(1, 'transition', transition={'to': 'review'}), event(2, 'update'),
                          sides={('chg_0002', 'n_example'): (node(lifecycle='review'), node())})
        cache = {}
        span = draft_spans(self.root, history, ['n_example'], 20, cache=cache)['n_example']
        self.assertEqual(span['lastEntered'], 'chg_0002')
        history.events.append(event(3))
        draft_spans(self.root, history, ['n_example'], 20, cache=cache)
        self.assertEqual(history.reads, 1)

    def held(self):
        return node(content={'x-draftHold': {'reason': 'Provider contract is pending',
                                             'changeSetId': 'chg_0001', 'heldSince': 'chg_0001'}})

    def test_hold_validity_exhaustion_and_restore_floor(self):
        held = self.held()
        history = History(event(0, 'create'), event(1, 'update'))
        self.assertEqual(self.row(history, self.query([held]))['state'], 'held')
        history.events.extend(event(i) for i in range(2, 103))
        self.assertEqual(self.row(history, self.query([held]))['state'], 'hold_exhausted')
        history.events.append(event(103, 'restore'))
        history.sides[('chg_0103', 'n_example')] = (node(), held)
        self.assertEqual(self.row(history, self.query([held]))['state'], 'hold_invalid')

    def test_invalid_hold_stays_fresh_until_due(self):
        history = History(event(0, 'create'))
        self.assertEqual(self.row(history, self.query([self.held()]))['state'], 'fresh')
        history.events.extend(event(i) for i in range(1, 22))
        self.assertEqual(self.row(history, self.query([self.held()]))['state'], 'hold_invalid')

    def test_implementation_hold_expires_on_confirmed_binding(self):
        held = self.held()
        held['content']['x-draftHold']['until'] = {'kind': 'implementation', 'ref': 'n_example'}
        query = self.query([held])
        query.artifacts = {'a_code': {'bindings': [{'nodeId': 'n_example', 'relation': 'implements', 'status': 'confirmed'}]}}
        self.assertEqual(self.row(History(event(0, 'create'), event(1, 'update')), query)['state'], 'hold_expired')

    def test_implementation_hold_follows_a_rekeyed_nodes_alias(self):
        from inspan.core.draft_hold import write_errors
        held = self.held()
        held.update(key='EX-002', keyAliases=['EX-001'])
        held['content']['x-draftHold']['until'] = {'kind': 'implementation', 'ref': 'EX-001'}
        query = self.query([held])
        query.artifacts = {'a_code': {'bindings': [{'nodeId': held['id'], 'relation': 'implements',
                                                   'status': 'confirmed'}]}}
        self.assertEqual(write_errors(node(), held, estimate=False, nodes=query.nodes), [])
        self.assertEqual(self.row(History(event(0, 'create'), event(1, 'update')), query)['state'], 'hold_expired')

    def test_cache_is_optional_and_never_follows_symlinks(self):
        history = History(event(0, 'create'))
        self.row(history)
        self.assertFalse((self.root / 'cache').exists())
        (self.root / 'cache').mkdir()
        target = self.root / 'unrelated.json'
        target.write_text('unchanged')
        (self.root / 'cache/drafts.json').symlink_to(target)
        self.row(history)
        self.assertEqual(target.read_text(), 'unchanged')

    def test_budget_timeout_returns_none_and_unsettled_slots_omit_holds(self):
        query = self.query([node(content={'x-slot': 'sl_example'})])
        self.assertIsNone(draft_rows(self.root, query, History(), budget_ms=0))
        self.assertEqual(unsettled_slots(query), {'sl_example': ['n_example']})
        self.assertEqual(unsettled_slots(query, {'items': [{'nodeId': 'n_example', 'state': 'held'}]}), {})

    def test_500_drafts_2000_changes_need_no_journals(self):
        nodes = [node(f'n_{i:04}') for i in range(500)]
        first = event(0)
        first['record']['operations'] = [{'entity': 'node', 'action': 'create', 'targetId': n['id']} for n in nodes]
        history = History(first, *(event(i) for i in range(1, 2000)))
        start = time.monotonic()
        rows = draft_rows(self.root, self.query(nodes), history)['items']
        self.assertEqual(len(rows), 500)
        self.assertEqual(history.reads, 0)
        self.assertLess(time.monotonic() - start, 1.5)
