"""Important values (`content.x-important`): a design value the person or a source said to keep or called important.
A change that breaks one raises the important_change risk: approval is required in every mode, it is never deferred,
and only a person approves it, under every decider: an AI decision never does. A config that still carries
approval.important is ignored by Core: `inspan validate` warns IMPORTANT_SETTING_IGNORED and an update_config change
that removes the key weakens nothing.

Unit checks run on in-memory Nodes; journeys run the real CLI on a temporary loop-preset project with AI decision mode
turned on by a person at a patched terminal (test_ai_decides.AiDecidesJourney). Approvals are synthetic test-only
records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import subprocess
import unittest

from test_ai_decides import AI, WHY, AiDecidesJourney
from test_cli import CLI
from inspan.cli import apply as cli_apply
from inspan.core import approval as core_approval
from inspan.core.ai_decisions import decider_status
from inspan.core.apply_engine import ApplyError, apply_changeset
from inspan.core.important import (BROAD, CODE, IGNORED, ImportantError, broad_warnings, broken_important,
                                   change_kind, check_important, holds, important_records, says_keep, setting_warning,
                                   unmarked_warnings)
from inspan.core.model_store import read_snapshot
from inspan.core.query import ModelQuery
from inspan.gui import approve as gui_approve

WHY_MARK = 'Keep at most 1000 rows, as decided'
MARK = {'path': '/content/description', 'value': 'At most 1000 rows', 'why': WHY_MARK}


def node(content, lifecycle='draft', **extra):
    return {'id': 'n_mark_node', 'key': 'DOM-006', 'layer': 'L1', 'type': 'business_rule', 'lifecycle': lifecycle,
            'summary': 'Export limit', 'content': content, **extra}


def held(**content):
    return node({'description': 'At most 1000 rows', 'states': ['open', 'done'], 'x-important': [
        MARK, {'path': '/content/states', 'value': 'done', 'why': 'done stays a state'}], **content})


class CheckImportantTests(unittest.TestCase):
    def refused(self, entry, before=None):
        with self.assertRaises(ImportantError) as raised:
            check_important(node({'description': 'At most 1000 rows', 'x-important': [entry]}), before)
        self.assertEqual(raised.exception.code, CODE)
        self.assertTrue(str(raised.exception).startswith(CODE + ':'))
        return str(raised.exception)

    def test_malformed_entries_are_invalid(self):
        self.assertIn('~', self.refused({**MARK, 'path': '/content/a~2b'}))
        self.assertIn('annotation key', self.refused({**MARK, 'path': '/content/x-conflicts'}))
        self.refused({**MARK, 'path': '/title'})
        self.refused({**MARK, 'path': '/content'})
        self.refused({**MARK, 'why': ''})
        self.refused({**MARK, 'why': '   '})
        self.refused({**MARK, 'why': 'x' * 501})
        self.refused({'path': '/content/description', 'why': WHY_MARK})
        self.refused({'path': '/content/description', 'value': 'At most 1000 rows', 'quote': WHY_MARK})
        self.refused({**MARK, 'extra': 1})
        with self.assertRaises(ImportantError):
            check_important(node({'x-important': []}))
        with self.assertRaises(ImportantError):
            check_important(node({'description': 'x', 'x-important': [MARK] * 21}))

    def test_a_written_entry_must_hold_and_a_stored_one_is_read_for_shape_only(self):
        missing = {**MARK, 'path': '/content/nowhere'}
        self.assertIn('does not resolve', self.refused(missing))
        self.refused({**MARK, 'value': 'At most 500 rows'})
        stored = node({'description': 'At most 1000 rows', 'x-important': [missing]})
        check_important(stored)  # as stored: shapes only
        check_important(stored, stored)  # an entry the write leaves as it is
        check_important(held())
        check_important(held(), None)
        check_important(node({'description': 'd', 'x-important': [{'path': '/summary', 'value': 'Export limit',
                                                                   'why': 'q', 'sourceRefs': ['docs/a.md']}]}), None)

    def test_compile_refuses_a_malformed_entry(self):
        from inspan.core.content_validation import ContentValidator
        _, errors, _ = ContentValidator({}).validate(node({'description': 'x', 'x-important': [{**MARK, 'why': ''}]}))
        self.assertTrue(errors and errors[0].startswith(CODE))


class BrokenImportantTests(unittest.TestCase):
    def test_what_breaks_an_entry(self):
        before = held()
        changed = held(description='At most 5000 rows')
        self.assertEqual(broken_important(before, changed), [MARK])
        removed = held(states=['open'])
        self.assertEqual([entry['path'] for entry in broken_important(before, removed)], ['/content/states'])
        self.assertEqual(broken_important(before, held(states=['done', 'open'])), [], 'another order keeps it')
        self.assertEqual(broken_important(before, held(states=['open', 'done', 'archived'])), [], 'an added element')
        self.assertEqual(broken_important(before, held(conditions=['weekday'])), [], 'an unrelated value added')
        dropped = held()
        dropped['content']['x-important'] = dropped['content']['x-important'][1:]
        self.assertEqual(broken_important(before, dropped), [MARK], 'an entry removed')
        edited = held()
        edited['content']['x-important'][0] = {**MARK, 'why': 'something else'}
        self.assertEqual(broken_important(before, edited), [MARK], 'an entry edited')
        self.assertEqual(len(broken_important(before, None)), 2, 'deleted, trashed or erased')
        self.assertEqual(len(broken_important(before, held(**{}) | {'lifecycle': 'deprecated'})), 2, 'deprecated')
        self.assertEqual(len(broken_important(before, held(), restructured=True)), 2, 'merged or split')
        self.assertEqual(broken_important(before, held(description='At most 1000 rows', summary_note='x')), [])
        self.assertEqual(broken_important(node({'description': 'x'}), node({'description': 'y'})), [], 'none marked')

    def test_a_change_that_restores_a_marked_value_breaks_nothing(self):
        drifted = held(description='At most 5000 rows')  # changed earlier with the person's approval
        self.assertFalse(holds(drifted, MARK))
        self.assertEqual(broken_important(drifted, held()), [])
        self.assertEqual(broken_important(drifted, held(description='At most 9000 rows')), [], 'it did not hold')

    def test_changed_or_removed(self):
        before = held()
        rewritten = held(description='At most 5000 rows')
        rewritten['content']['x-important'][0] = {**MARK, 'value': 'At most 5000 rows', 'why': 'Now 5000, as agreed'}
        self.assertEqual(change_kind(before, rewritten, MARK), 'changed')
        [record] = important_records(before, broken_important(before, rewritten), rewritten)
        self.assertEqual(record, {'nodeId': 'n_mark_node', 'key': 'DOM-006', 'path': '/content/description',
                                  'why': WHY_MARK, 'value': 'At most 1000 rows', 'change': 'changed',
                                  'newValue': 'At most 5000 rows'})
        reworded = held()
        reworded['content']['x-important'][0] = {**MARK, 'why': 'Still 1000'}
        self.assertEqual(change_kind(before, reworded, MARK), 'changed', 'only the words changed')
        unmarked = held(description='At most 5000 rows')  # the value changed, the entry left as it was
        [record] = important_records(before, broken_important(before, unmarked), unmarked)
        self.assertEqual((record['change'], record['newValue']), ('removed', 'At most 5000 rows'))
        dropped = held()
        dropped['content']['x-important'] = dropped['content']['x-important'][1:]
        self.assertEqual(change_kind(before, dropped, MARK), 'removed')
        self.assertEqual(change_kind(before, None, MARK), 'removed')
        [record] = important_records(before, [MARK], None)
        self.assertNotIn('newValue', record)
        self.assertEqual(change_kind(before, held() | {'lifecycle': 'deprecated'}, MARK), 'removed')
        self.assertEqual(change_kind(before, rewritten, MARK, restructured=True), 'removed')

    def test_an_array_element_removed_is_never_changed_by_a_sibling_or_a_moved_entry(self):
        """Each entry of an array path guards one element. Removing a marked element with its entry, while a sibling
        entry that was already there still holds, is `removed`; so is moving its entry onto an element that survives.
        Replacing the element (an element the array did not hold) with its entry rewritten is `changed`, and each
        successor answers one broken entry."""
        kr = {'path': '/content/regions', 'value': 'KR', 'why': 'Keep shipping to KR'}
        jp = {'path': '/content/regions', 'value': 'JP', 'why': 'Keep shipping to JP'}
        before = node({'regions': ['KR', 'JP'], 'x-important': [kr, jp]})
        dropped = node({'regions': ['JP'], 'x-important': [jp]})
        self.assertEqual(broken_important(before, dropped), [kr])
        self.assertEqual(change_kind(before, dropped, kr), 'removed')
        [record] = important_records(before, [kr], dropped)
        self.assertEqual((record['change'], record['newValue']), ('removed', ['JP']))
        moved = node({'regions': ['JP'], 'x-important': [{**kr, 'value': 'JP', 'why': 'JP only now'}, jp]})
        self.assertEqual(change_kind(before, moved, kr), 'removed', 'its entry moved onto a surviving element')
        replaced = node({'regions': ['CN', 'JP'], 'x-important': [{**kr, 'value': 'CN', 'why': 'CN instead'}, jp]})
        self.assertEqual(change_kind(before, replaced, kr), 'changed')
        reworded = node({'regions': ['KR', 'JP'], 'x-important': [{**kr, 'why': 'KR stays, reworded'}, jp]})
        self.assertEqual(change_kind(before, reworded, kr), 'changed', 'only the words changed')
        # Both elements replaced, one new entry: one successor answers one broken entry.
        both = node({'regions': ['CN'], 'x-important': [{**kr, 'value': 'CN', 'why': 'CN instead'}]})
        records = important_records(before, broken_important(before, both), both)
        self.assertEqual(sorted(item['change'] for item in records), ['changed', 'removed'])


class UnmarkedHintTests(unittest.TestCase):
    def test_keep_words_in_an_explicit_reason_without_an_entry(self):
        self.assertTrue(says_keep('IMPORTANT: no case folding'))
        self.assertTrue(says_keep('The spec calls it a principle of the app'))
        self.assertTrue(says_keep('Keep case folding from now on'))
        self.assertTrue(says_keep('완료 항목 보존은 이 앱의 원칙이다'))
        self.assertTrue(says_keep('이 결정은 앞으로도 유지한다'))
        self.assertFalse(says_keep('Raise the keeper limit'))
        # A version number or a decimal is not a sentence end; Korean lasting words need not touch 유지.
        for lasting in ('We keep v1.0 files readable from now on', 'Keep the 0.5 rate going forward',
                        '항상 이 값을 유지', '계속해서 유지한다', '반드시 이 순서를 유지하라', '이 값은 중요하다'):
            with self.subTest(reason=lasting):
                self.assertTrue(says_keep(lasting))
        for plain in ('SKU 중요도 등급을 추가한다', '중요하지 않은 문구 수정', '항상 표시한다. 기존 값은 유지'):
            with self.subTest(reason=plain):
                self.assertFalse(says_keep(plain))
        # Loop-12 round 5: 14 hints on reasons that stated a constraint of the change, never a lasting decision;
        # each led to a mark (storage version, sort default, a formula) or a turn spent deciding not to mark.
        for constraint in ('The user said to keep it', 'This stays as decided', 'Keep the existing data. It always '
                           'opened', '이 결정은 유지한다', '그대로 둔다',
                           '저장 형식은 version 1 그대로 두고 due가 없는 기존 데이터는 그대로 열린다',
                           '기존 total·done·rate는 그대로 두라고 정했다', 'SAVE_FAILED 시 기록 유지',
                           '정렬 옵션을 주지 않은 기존 호출의 결과 유지'):
            with self.subTest(reason=constraint):
                self.assertFalse(says_keep(constraint))
        update = {'opId': 'op_a', 'action': 'update_node', 'nodeId': 'n_a', 'basis': 'user_explicit',
                  'reason': '태그는 대소문자를 구분하지 않고 앞으로도 유지한다',
                  'changes': [{'op': 'replace', 'path': '/content/description', 'value': 'x'}]}
        [line] = unmarked_warnings([update], {'n_a': node({'description': 'y'})})
        self.assertTrue(line.startswith('op_a: IMPORTANT_UNMARKED: '))
        marked = {**update, 'changes': update['changes'] + [{'op': 'add', 'path': '/content/x-important',
                                                             'value': [MARK]}]}
        self.assertEqual(unmarked_warnings([marked], {'n_a': node({'description': 'y'})}), [])
        self.assertEqual(unmarked_warnings([{**update, 'basis': 'inferred'}], {}), [], 'inferred: no hint')
        self.assertEqual(unmarked_warnings([update], {'n_a': held()}), [], 'the Node holds an entry already')
        create = {'opId': 'op_c', 'action': 'create_node', 'tempId': 'tmp:c', 'basis': 'source_explicit',
                  'reason': 'The spec says this rule is important', 'node': {'content': {'description': 'x'}}}
        self.assertEqual(len(unmarked_warnings([create], {})), 1)
        create['node']['content']['x-important'] = [MARK]
        self.assertEqual(unmarked_warnings([create], {}), [])


class BroadHintTests(unittest.TestCase):
    def test_an_entry_that_marks_a_whole_free_text_warns(self):
        live = {'n_a': node({'description': 'Stored as version 1', 'storageVersion': 1})}

        def update(entry):
            return {'opId': 'op_a', 'action': 'update_node', 'nodeId': 'n_a', 'basis': 'user_explicit', 'reason': 'x',
                    'changes': [{'op': 'add', 'path': '/content/x-important', 'value': [entry]}]}
        [line] = broad_warnings([update({'path': '/content/description', 'value': 'Stored as version 1',
                                         'why': 'stays version 1'})], live)
        self.assertTrue(line.startswith(f'op_a: {BROAD}: n_a x-important /content/description marks a whole description'))
        self.assertIn('mark the specific value the person said to keep; put it in its own field or parameter', line)
        self.assertEqual(broad_warnings([update({'path': '/content/storageVersion', 'value': 1, 'why': 'v1'})], live),
                         [], 'the narrow value')
        self.assertEqual(len(broad_warnings([update({'path': '/summary', 'value': 'Export limit', 'why': 'w'})],
                                            live)), 1)
        long_text = 'x' * 121
        create = {'opId': 'op_c', 'action': 'create_node', 'tempId': 'tmp:c', 'node': {'content': {
            'rule': long_text, 'x-important': [{'path': '/content/rule', 'value': long_text, 'why': 'w'}]}}}
        self.assertIn('a text of 121 characters', broad_warnings([create], {})[0])
        # An entry the Node holds already, as it is, is not this write's: no hint.
        marked = {'n_a': node({'description': 'd', 'x-important': [{'path': '/content/description', 'value': 'd',
                                                                    'why': 'w'}]})}
        edit = {'opId': 'op_e', 'action': 'update_node', 'nodeId': 'n_a', 'basis': 'user_explicit', 'reason': 'x',
                'changes': [{'op': 'add', 'path': '/content/x-important/-',
                             'value': {'path': '/summary', 'value': 'Export limit', 'why': 'w'}}]}
        self.assertEqual(len(broad_warnings([edit], marked)), 1)

    def test_invalid_entries_name_the_path_forms(self):
        for entry, words in (({**MARK, 'path': '/excludes'}, '/content/<key>/<index> for an array element'),
                             ({**MARK, 'path': '/content/nowhere'}, 'does not resolve on this Node'),
                             ({**MARK, 'path': '/content/x-kept'}, 'add one in this operation'),
                             ({**MARK, 'path': '/content/states', 'value': ['open']}, 'value is one element of it')):
            with self.subTest(entry['path']):
                with self.assertRaises(ImportantError) as raised:
                    check_important(node({'description': 'At most 1000 rows', 'states': ['open'], 'x-kept': 1,
                                          'x-important': [entry]}), None)
                self.assertIn(words, str(raised.exception))


class ApprovalRuleTests(unittest.TestCase):
    RECORD = [{'nodeId': 'n_mark_node', 'key': 'DOM-006', 'path': '/content/description', 'why': WHY_MARK,
               'value': 'At most 1000 rows', 'change': 'removed'}]
    CHANGED = [{**RECORD[0], 'change': 'changed', 'newValue': 'At most 5000 rows'}]

    def requirement(self, mode, risks=('important_change',), records=None, decider='ai', **config):
        nodes = {'n_mark_node': {'layer': 'L1', 'lifecycle': 'draft'}}
        return core_approval.approval_requirement(
            {'approval': {'defaultMode': mode, **config}}, nodes, {'n_mark_node'}, set(risks),
            operations=[{'id': 'op_a', 'entity': 'node', 'action': 'update'}], impacts=[], explain=True,
            operation_types={'node.update'}, risk_operations={'important_change': {'op_a'}},
            important=self.RECORD if records is None else records,
            open_deferred=0 if 'deferReview' in config else None, decider=decider)

    def test_required_in_every_mode_with_its_own_rule(self):
        for mode in ('autonomous', 'balanced', 'strict'):
            with self.subTest(mode=mode):
                found = self.requirement(mode)
                self.assertTrue(found['required'])
                self.assertEqual(found['importantChanges'], self.RECORD)
                [rule] = [rule for rule in found['requiredBy'] if rule['rule'] == 'important_change']
                self.assertEqual(rule, {'rule': 'important_change', 'nodeIds': ['n_mark_node'],
                                        'operationIds': ['op_a'], 'message': core_approval.IMPORTANT_CHANGE_TEXT})
                self.assertEqual(found['aiDecision']['notDecidable'], ['important_change'])
                self.assertFalse(found['aiDecision']['decidable'])
        plain = self.requirement('autonomous', risks=())
        self.assertFalse(plain['required'])
        self.assertNotIn('importantChanges', plain)

    def test_never_ai_decidable_whatever_the_config_says(self):
        for important in (None, 'confirm', 'ai'):
            config = {} if important is None else {'important': important}
            for records in (self.RECORD, self.CHANGED):
                with self.subTest(important=important, change=records[0]['change']):
                    found = self.requirement('balanced', records=records, **config)
                    self.assertTrue(found['required'])
                    self.assertEqual((found['aiDecision']['decidable'], found['aiDecision']['notDecidable']),
                                     (False, ['important_change']))
                    person = self.requirement('balanced', records=records, decider='person', **config)
                    self.assertTrue(person['required'])
                    self.assertNotIn('aiDecision', person)

    def test_never_deferred(self):
        found = self.requirement('balanced', deferReview={'maxOpen': 5})
        self.assertEqual(found['deferral'], {'status': 'blocked', 'blockedBy': ['important_change']})
        self.assertTrue(found['required'])
        self.assertIn('important_change', core_approval.DEFER_BLOCKS)
        self.assertIn('important_change', core_approval.NOT_DECIDABLE)
        ignored = self.requirement('balanced', records=self.CHANGED, important='ai', deferReview={'maxOpen': 5})
        self.assertEqual(ignored['deferral']['blockedBy'], ['important_change'])
        self.assertFalse(ignored['aiDecision']['decidable'])

    def test_the_setting_weakens_nothing_either_way(self):
        base = {'defaultMode': 'balanced'}
        for before, after in ((base, {**base, 'important': 'ai'}), ({**base, 'important': 'ai'}, base),
                              ({**base, 'important': 'confirm'}, {**base, 'important': 'ai'})):
            self.assertEqual(core_approval.terminal_settings(before, after), [])

    def test_the_setting_warning(self):
        self.assertIsNone(setting_warning({'approval': {'defaultMode': 'balanced'}}))
        self.assertIsNone(setting_warning(None))
        line = setting_warning({'approval': {'defaultMode': 'balanced', 'important': 'ai'}})
        self.assertTrue(line.startswith(f'config.json: {IGNORED}: approval.important ("ai") is ignored'))
        self.assertIn('requires a person or an explicitly delegated all-scope AI approval', line)
        self.assertIn('"/approval/important"', line)


class ImportantJourney(AiDecidesJourney):
    def setUp(self):
        super().setUp()
        self.limit = self.created(self.node('limit', 'L6', 'feature_specification', 'Export tasks',
                                            description='At most 1000 rows', **{'x-important': [MARK]}))['tmp:limit']

    def update(self, value, op_id='op_limit'):
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        return {'opId': op_id, 'action': 'update_node', 'nodeId': self.limit, 'expectedRevision': revision,
                'basis': 'user_explicit', 'reason': 'The user asked for a higher limit',
                'changes': [{'op': 'replace', 'path': '/content/description', 'value': value}]}

    def key(self):
        return ModelQuery(self.store).nodes[self.limit]['key']


class ConfirmJourneyTests(ImportantJourney):
    def test_by_default_under_the_ai_decider_only_the_person_approves_it(self):
        self.assertEqual(self.decides('on')['status'], 'applied')
        path = self.proposal(self.update('At most 5000 rows'))
        checked = json.loads(self.execute('validate-proposal', path).stdout)
        [warning] = [line for line in checked['warnings'] if 'IMPORTANT_CHANGE' in line]
        self.assertEqual(warning, f'op_limit: IMPORTANT_CHANGE: {self.key()} /content/description: "At most 1000 rows" '
                                  f'-> "At most 5000 rows" (removed; important: "{WHY_MARK}"); explicit approval '
                                  'required (person, or AI with delegated all scope)')
        stopped = self.change_args(path, code=cli_apply.CHANGE_APPROVAL)
        self.assertIn(warning, stopped['compileWarnings'])
        requirement = stopped['approvalRequirement']
        self.assertIn('important_change', requirement['riskFlags'])
        self.assertEqual(requirement['deferral'], {'status': 'blocked', 'blockedBy': ['important_change']})
        self.assertEqual(requirement['aiDecision']['notDecidable'], ['important_change'])
        expected = [{'nodeId': self.limit, 'key': self.key(), 'path': '/content/description', 'why': WHY_MARK,
                     'value': 'At most 1000 rows', 'change': 'removed', 'newValue': 'At most 5000 rows'}]
        self.assertEqual((stopped['importantChanges'], requirement['importantChanges']), (expected, expected))
        self.assertEqual((stopped['aiDecidable'], stopped['blockedOn']), (False, ['human_approval']))
        self.assertNotIn('decideLine', stopped)
        prepared_path = stopped['files']['prepared']
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        self.assertTrue(any(line.startswith('IMPORTANT_CHANGE: ') for line in prepared['warnings']))
        # The person's lines: ask them in the conversation, record only their yes with their name and words.
        prepared_name = stopped['files']['prepared']
        self.assertEqual(stopped['personArgv'][-4:], ['--by', '<name>', '--reason', '<their words>'])
        self.assertIn('--non-interactive', stopped['personArgv'])
        self.assertTrue(stopped['nextSteps'][0].endswith(' --by <name> --reason <their words>'))
        # The text form: the important line and the person's lines, never an AI's.
        text = self.execute('change', path, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn(f'This changes a value marked important ({self.key()} /content/description: "At most 1000 rows" '
                      f'-> "At most 5000 rows" (removed; "{WHY_MARK}")): only the person decides it: ask them in the '
                      'conversation', text)
        self.assertIn('never record it on your own; write no code that assumes it until then. On their yes, with '
                      'their name and their words:', text)
        tail = text.split('their name and their words:\n', 1)[1].splitlines()
        self.assertIn('approve', tail[0])
        self.assertIn('--non-interactive', tail[0])
        self.assertTrue(tail[0].endswith('--by <name> --reason <their words>'))
        self.assertIn('--approval', tail[1])
        self.assertEqual(tail[2], 'Or the person approves it in their own terminal (or in inspan gui):')
        self.assertIn('--approve', tail[3])
        self.assertFalse(any(word in text for word in ('--ai-decide', 'approve --ai', 'step by step')))
        self.assertTrue(Path(prepared_name).exists())
        # --ai-decide approves nothing; approve --ai and an ai_decision approval file are refused.
        tried = self.change_args(path, '--replace', '--ai-decide', AI, *WHY, code=cli_apply.CHANGE_APPROVAL)
        self.assertTrue(any('AI_NOT_DECIDABLE: important_change' in note for note in tried['notes']))
        prepared_path = tried['files']['prepared']
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        self.assertEqual(self.error('approve', prepared_path, '--ai', AI, *WHY), 'AI_NOT_DECIDABLE')
        before = read_snapshot(self.store)
        with self.assertRaises(ApplyError) as raised:
            apply_changeset(self.store, prepared, {
                'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': AI,
                'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'ai_decision', 'reason': 'x',
                'evidence': [{'reference': 'a', 'description': 'b'}]})
        self.assertEqual(raised.exception.code, 'AI_NOT_DECIDABLE')
        self.assertEqual(read_snapshot(self.store), before)
        # Not terminal-only: the GUI's pending card can approve or reject it; its warning names the decision.
        self.assertIsNone(gui_approve.blocked_by(prepared, {'state': 'absent'}))
        self.assertTrue(gui_approve.can_reject(prepared, {'state': 'absent'}))
        self.assertIn('important_change', decider_status(self.store)['notDecidable'])
        # The person approves it at their terminal (a synthetic record of theirs) and it applies.
        approval = self.save('person.approval.json', self.person(prepared))
        self.assertEqual(json.loads(self.execute('apply', prepared_path, '--approval', approval).stdout)['status'],
                         'applied')

    @staticmethod
    def person(prepared, via='interactive_tty'):
        record = {'status': 'approved', 'requestHash': prepared['requestHash'],
                  'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-24T00:00:00Z'}
        return {**record, 'approvedVia': via} if via else record

    def stopped_request(self):
        stopped = self.change_args(self.proposal(self.update('At most 5000 rows')), code=cli_apply.CHANGE_APPROVAL)
        prepared_path = stopped['files']['prepared']
        return stopped, prepared_path, json.loads(Path(prepared_path).read_text(encoding='utf-8'))

    def person_said_yes(self):
        """The person's yes said in the conversation, recorded without a terminal with their name and words
        (approvedVia non_interactive with reason), approves a change of a value marked important. A record without
        their words, one that states no approvedVia, and one in an AI's name never do; nor does an AI's --by."""
        stopped, prepared_path, prepared = self.stopped_request()
        out = self.directory / 'design' / 'said.approval.json'
        self.assertEqual(self.error('approve', prepared_path, '--by', 'jihong', '--non-interactive', '--out', out),
                         'INVALID_INPUT')  # no words of theirs
        self.assertEqual(self.error('approve', prepared_path, '--by', 'jihong', '--out', out),
                         'NON_INTERACTIVE_APPROVAL')  # stdin is not a terminal here
        self.assertEqual(self.error('approve', prepared_path, '--by', AI, '--reason', 'yes', '--non-interactive',
                                    '--out', out), 'INVALID_INPUT')  # an AI is not the person
        self.assertFalse(out.exists())
        before = read_snapshot(self.store)
        words = {'reason': 'Yes, raise it to 5000 rows'}
        for via, extra in (('non_interactive', {}), (None, words), ('non_interactive', {**words, 'approvedBy': AI})):
            with self.assertRaises(ApplyError) as raised:
                apply_changeset(self.store, prepared, {**self.person(prepared, via), **extra})
            self.assertEqual(raised.exception.code, 'APPROVAL_REQUIRED', via)
            self.assertIn('marked important', str(raised.exception))
            self.assertEqual(read_snapshot(self.store), before)
        argv = list(stopped['personArgv'][1:])
        argv[argv.index('<name>')] = 'test-only-synthetic-human'
        argv[argv.index('<their words>')] = words['reason']
        argv[argv.index('--out') + 1] = str(out)
        record = json.loads(self.execute(*argv).stdout)
        self.assertEqual((record['approvedVia'], record['reason']), ('non_interactive', words['reason']))
        applied = json.loads(self.execute('apply', prepared_path, '--approval', out).stdout)
        self.assertEqual(applied['status'], 'applied')
        trace = json.loads(self.execute('trace', applied['changeSetId']).stdout)
        self.assertEqual(trace['changeSet']['approval']['reason'], words['reason'])

    def test_the_persons_yes_from_the_conversation_approves_it_under_the_ai_decider(self):
        self.assertEqual(self.decides('on')['status'], 'applied')
        self.person_said_yes()

    def test_the_persons_yes_from_the_conversation_approves_it_under_the_person_decider(self):
        self.person_said_yes()

    def test_the_gui_approves_it(self):
        _, prepared_path, prepared = self.stopped_request()
        approval = self.save('design/gui.approval.json', self.person(prepared, 'gui'))
        self.assertEqual(json.loads(self.execute('apply', prepared_path, '--approval', approval).stdout)['status'],
                         'applied')

    def test_a_waiting_important_change_names_the_person_line(self):
        stopped, prepared_path, _ = self.stopped_request()
        # A command that needs the applied ChangeSet stops on it with the person's lines (CHANGESET_PENDING_APPROVAL).
        error = cli_apply.pending_approval(self.store, stopped['changeSetId'], then='inspan finish X').as_dict()
        self.assertEqual((error['code'], error['owner']), ('CHANGESET_PENDING_APPROVAL', 'human'))
        self.assertIn('ask them in the conversation', error['message'])
        self.assertEqual(error['personArgv'][-4:], ['--by', '<name>', '--reason', '<their words>'])
        self.assertEqual(error['applyArgv'][:2], ['inspan', 'apply'])
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [item] = report['categories']['pending']['items']
        self.assertEqual((item['state'], item['owner']), ('approval_required', 'human'))
        self.assertEqual([entry['path'] for entry in item['importantChanges']], ['/content/description'])
        self.assertEqual(item['personArgv'][:3], ['inspan', 'approve', item['prepared']])
        self.assertEqual(item['applyArgv'][:3], ['inspan', 'apply', item['prepared']])
        text = self.execute('open-items', '--category', 'pending').stdout
        self.assertIn('important ', text)
        self.assertIn('the person decides it: ask them in the conversation; only on their yes', text)
        self.assertIn('--by <name> --reason <their words>', text)

    def test_an_unrelated_edit_and_a_rollback_that_restores_the_value_are_not_important_changes(self):
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        other = self.proposal({'opId': 'op_criteria', 'action': 'update_node', 'nodeId': self.limit,
                               'expectedRevision': revision, 'basis': 'user_explicit', 'reason': 'More criteria',
                               'changes': [{'op': 'add', 'path': '/content/acceptanceCriteria/-',
                                            'value': 'Export lists the rows'}]})
        result = self.change_args(other)
        self.assertNotIn('important_change', result['approvalRequirement']['riskFlags'])
        self.assertNotIn('importantChanges', result)
        # The person approves a change of the marked value but leaves the entry; rolling it back restores the value.
        stopped = self.change_args(self.proposal(self.update('At most 5000 rows')), code=cli_apply.CHANGE_APPROVAL)
        prepared = json.loads(Path(stopped['files']['prepared']).read_text(encoding='utf-8'))
        approval = self.save('person.approval.json', self.person(prepared))
        self.execute('apply', stopped['files']['prepared'], '--approval', approval)
        rollback = self.directory / 'design' / 'rollback.prepared.json'
        self.execute('rollback', stopped['changeSetId'], '--reason', 'Back to 1000 rows', '--out', rollback)
        restored = json.loads(rollback.read_text(encoding='utf-8'))['approvalRequirement']
        self.assertNotIn('important_change', restored['riskFlags'])
        self.assertNotIn('importantChanges', restored)

    def test_deleting_the_node_or_removing_the_entry_breaks_its_important_values(self):
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        deleted = self.change_args(self.proposal({'opId': 'op_drop', 'action': 'delete_node', 'nodeId': self.limit,
                                                  'expectedRevision': revision, 'basis': 'user_explicit',
                                                  'reason': 'Drop the export'}), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual([item['path'] for item in deleted['importantChanges']], ['/content/description'])
        self.assertIn('important_change', deleted['approvalRequirement']['riskFlags'])
        removed = self.change_args(self.proposal({
            'opId': 'op_unkeep', 'action': 'update_node', 'nodeId': self.limit, 'expectedRevision': revision,
            'basis': 'user_explicit', 'reason': 'Forget it',
            'changes': [{'op': 'remove', 'path': '/content/x-important'}]}), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(len(removed['importantChanges']), 1, 'removing the entry is a change of the value')

    def test_validate_and_compile_warn_of_a_broad_mark(self):
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        path = self.proposal({'opId': 'op_mark', 'action': 'update_node', 'nodeId': self.limit,
                              'expectedRevision': revision, 'basis': 'user_explicit', 'reason': 'Keep the title',
                              'changes': [{'op': 'add', 'path': '/content/x-important/-',
                                           'value': {**MARK, 'why': 'The person said to keep it'}}]})
        checked = json.loads(self.execute('validate-proposal', path).stdout)
        self.assertTrue(any(line.startswith('op_mark: IMPORTANT_BROAD: ') for line in checked['warnings']))
        compiled = json.loads(self.execute('compile', path).stdout)
        self.assertTrue(any('IMPORTANT_BROAD' in line for line in compiled['compileInfo']['warnings']))

    def test_a_proposal_that_writes_an_entry_that_does_not_hold_is_refused(self):
        revision = ModelQuery(self.store).nodes[self.limit]['revision']
        path = self.proposal({'opId': 'op_bad', 'action': 'update_node', 'nodeId': self.limit,
                              'expectedRevision': revision, 'basis': 'user_explicit', 'reason': 'Keep it',
                              'changes': [{'op': 'add', 'path': '/content/x-important/-',
                                           'value': {**MARK, 'value': 'At most 2 rows'}}]})
        result = self.change_args(path, code=1)
        self.assertTrue(any(CODE in error for error in result['validation']['errors']))


class IgnoredSettingJourneyTests(ImportantJourney):
    """A config that still carries approval.important ai: Core ignores it under both deciders."""

    def rewrite(self, value='At most 5000 rows'):
        """The value and its x-important entry rewritten together (changed)."""
        op = self.update(value)
        op['changes'].append({'op': 'replace', 'path': '/content/x-important/0',
                              'value': {'path': '/content/description', 'value': value,
                                        'why': 'The person raised the limit'}})
        return op

    def config_change(self, change, op_id):
        revision = ModelQuery(self.store).config['revision']
        path = self.proposal({'opId': op_id, 'action': 'update_config', 'basis': 'user_explicit',
                              'expectedRevision': revision, 'reason': 'The approval.important setting',
                              'changes': [change]})
        ran = subprocess.run([*CLI, 'change', str(path), '--format', 'json'], cwd=self.directory, text=True,
                             encoding='utf-8', capture_output=True, timeout=30,
                             env={key: value for key, value in os.environ.items() if key != 'PYTHONPATH'})
        self.assertIn(ran.returncode, (0, cli_apply.CHANGE_APPROVAL), ran.stderr)
        result = json.loads(ran.stdout)
        if result['status'] == 'approval_required':
            prepared_path = result['files']['prepared']
            prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
            self.assertNotIn('humanTerminal', prepared['approvalRequirement'])
            approval = self.save(f'design/{op_id}.approval.json', ConfirmJourneyTests.person(prepared))
            result = json.loads(self.execute('apply', prepared_path, '--approval', approval).stdout)
        self.assertEqual(result['status'], 'applied')
        return result

    def carry_setting(self):
        """approval.important ai written through Core (a person's approval; the setting weakens nothing)."""
        self.config_change({'op': 'add', 'path': '/approval/important', 'value': 'ai'}, 'op_carry')
        self.assertEqual(ModelQuery(self.store).config['approval']['important'], 'ai')

    def warnings(self):
        return json.loads(self.execute('validate').stdout)['warnings']

    def test_validate_names_the_setting_and_removing_it_weakens_nothing(self):
        self.assertFalse(any(IGNORED in line for line in self.warnings()))
        self.carry_setting()
        [line] = [line for line in self.warnings() if IGNORED in line]
        self.assertIn('approval.important ("ai") is ignored', line)
        self.assertEqual(self.execute('validate', '--fail-on', 'warning', code=1).returncode, 1)
        for args in (('important',), ('important', 'status'), ('important', 'ai'), ('ai-decides', 'confirm')):
            self.assertIn('invalid choice', self.execute('config', *args, code=64).stderr)  # no such setting
        self.config_change({'op': 'remove', 'path': '/approval/important'}, 'op_drop_setting')
        self.assertNotIn('important', ModelQuery(self.store).config['approval'])
        self.assertFalse(any(IGNORED in line for line in self.warnings()))

    def test_under_the_ai_decider_a_rewritten_value_stays_the_persons(self):
        self.carry_setting()
        self.assertEqual(self.decides('on')['status'], 'applied')
        status = decider_status(self.store)
        self.assertNotIn('important', status)
        self.assertIn('important_change', status['notDecidable'])
        self.assertNotIn('important_change', status['decidable'])
        path = self.proposal(self.rewrite())
        checked = json.loads(self.execute('validate-proposal', path).stdout)
        self.assertTrue(any('IMPORTANT_CHANGE' in line and line.endswith('explicit approval required (person, or AI with delegated all scope)')
                            for line in checked['warnings']))
        stopped = self.change_args(path, code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual([item['change'] for item in stopped['importantChanges']], ['changed'])
        self.assertEqual((stopped['aiDecidable'], stopped['notDecidable'], stopped['blockedOn']),
                         (False, ['important_change'], ['human_approval']))
        self.assertNotIn('decideLine', stopped)
        self.assertIn('personArgv', stopped)
        text = self.execute('change', path, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn('only the person decides it: ask them in the conversation', text)
        self.assertFalse(any(word in text for word in ('--ai-decide', 'approve --ai')))
        tried = self.change_args(path, '--replace', '--ai-decide', AI, *WHY, code=cli_apply.CHANGE_APPROVAL)
        self.assertTrue(any('AI_NOT_DECIDABLE: important_change' in note for note in tried['notes']))
        prepared_path = tried['files']['prepared']
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        self.assertEqual(self.error('approve', prepared_path, '--ai', AI, *WHY), 'AI_NOT_DECIDABLE')
        before = read_snapshot(self.store)
        with self.assertRaises(ApplyError) as raised:
            apply_changeset(self.store, prepared, {
                'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': AI,
                'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'ai_decision', 'reason': 'x',
                'evidence': [{'reference': 'a', 'description': 'b'}]})
        self.assertEqual(raised.exception.code, 'AI_NOT_DECIDABLE')
        self.assertIn('--non-interactive', str(raised.exception))  # the person's path
        self.assertEqual(read_snapshot(self.store), before)
        # The person's yes from the conversation, recorded with their name and words, applies it; the feed flags it.
        argv = list(tried['personArgv'][1:])
        argv[argv.index('<name>')] = 'test-only-synthetic-human'
        argv[argv.index('<their words>')] = 'Yes, raise it to 5000 rows'
        self.execute(*argv)
        applied = json.loads(self.execute('apply', prepared_path, '--approval',
                                          argv[argv.index('--out') + 1]).stdout)
        self.assertEqual(applied['status'], 'applied')
        feed = json.loads(self.execute('decisions').stdout)
        [entry] = [entry for entry in feed['items'] if entry['decisionId'] == f'{applied["changeSetId"]}#approval']
        self.assertEqual((entry['approvedVia'], entry['important']), ('non_interactive', True))

    def test_under_the_person_decider_it_changes_nothing(self):
        self.carry_setting()
        stopped = self.change_args(self.proposal(self.rewrite()), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(stopped['blockedOn'], ['human_approval'])
        self.assertNotIn('aiDecision', stopped['approvalRequirement'])
        self.assertEqual([item['change'] for item in stopped['importantChanges']], ['changed'])
        self.assertIn('personArgv', stopped)
        prepared_path = stopped['files']['prepared']
        self.assertEqual(self.error('approve', prepared_path, '--ai', AI, *WHY), 'AI_DECIDES_OFF')
        self.assertEqual(self.error('approve', prepared_path, '--by', 'jihong', '--non-interactive'),
                         'INVALID_INPUT')  # the person's words are needed
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        self.assertTrue(any(line.startswith('IMPORTANT_CHANGE: ') and line.endswith('explicit approval required '
                                                                                  '(person, or AI with delegated all scope)')
                            for line in prepared['warnings']))


if __name__ == '__main__':
    unittest.main()
