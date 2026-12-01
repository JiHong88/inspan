"""`content.x-notInCode` (core/not_in_code.py): the vocabulary design lag compares with code, the entry shape a
Proposal must write, and how a stored value is read (a broken entry acknowledges nothing)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import unittest

from test_artifact_model import ArtifactCase
from inspan.core.model_store import decode_json, encode_json
from inspan.core.not_in_code import FIELD, MAX_ENTRIES, read_acks, vocabulary, write_errors
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.query import ModelQuery
from inspan.core.validate_proposal import check_proposal


def ack(term, why=None):
    return {'term': term, 'why': why or f'the design still holds {term}; the code spells it another way'}


def node(content=None, **extra):
    return {'id': 'n_dom_002', 'title': 'Order states', 'content': {'description': 'x', **(content or {})}, **extra}


class VocabularyTests(unittest.TestCase):
    def test_identifier_shaped_words_only(self):
        found = vocabulary(node({'rules': [
            'ORDER_CREATED and APPROVED and the work_order.manager_id column; approvedAt by the isBuyer flag',
            'RULE-C3 and D-24 are references; see src/order_service.py and {placeholder_name}',
            'Short ALL caps like API, words like Order or order stay out']}, summary='uses created_at'))
        self.assertEqual(found, {'ORDER_CREATED', 'APPROVED', 'work_order', 'manager_id', 'approvedAt', 'isBuyer',
                                 'created_at'})

    def test_annotations_are_left_out_but_code_values_count(self):
        found = vocabulary(node({'x-notes': 'LEGACY_FLAG was here', 'x-conflicts': [{'topic': 'old_column'}],
                                 'x-codeValues': {'in_progress': 'IN_PROGRESS', 'held': 'Held', 'odd': 'not a name'},
                                 FIELD: [ack('SOME_TERM')]}))
        self.assertEqual(found, {'IN_PROGRESS', 'Held'})


class WriteTests(unittest.TestCase):
    def errors(self, value, before=None, whys=None, content=None):
        after = node({'rules': ['APPROVED and manager_id and CREATED'], **(content or {}), FIELD: value})
        return write_errors(before, after, whys=whys)

    def test_a_well_formed_value_has_no_error(self):
        self.assertEqual(self.errors([ack('APPROVED'), ack('manager_id')]), [])
        self.assertEqual(self.errors([]), [])

    def test_each_rule_is_refused_at_its_pointer(self):
        cases = {
            'term the Node does not state': ([ack('FUTURE_STATE')], '/0/term', 'not a word this Node states'),
            'placeholder why': ([ack('APPROVED', '<why>')], '/0/why', 'says nothing'),
            'empty-word why': ([ack('APPROVED', 'TBD.')], '/0/why', 'says nothing'),
            'blank why': ([{'term': 'APPROVED', 'why': '   '}], '/0/why', ''),
            'missing why': ([{'term': 'APPROVED'}], '/0', 'why'),
            'long why': ([ack('APPROVED', 'x' * 501)], '/0/why', ''),
            'not a code word': ([ack('two words')], '/0/term', ''),
            'unknown key': ([dict(ack('APPROVED'), note='x')], '/0', ''),
            'repeated term': ([ack('APPROVED'), ack('APPROVED', 'another reason entirely')], '/1/term', 'repeats'),
            'repeated why': ([ack('APPROVED', 'same words'), ack('manager_id', 'Same  words')], '/1/why', 'repeats'),
        }
        for name, (value, pointer, words) in cases.items():
            with self.subTest(name):
                errors = self.errors(value)
                self.assertTrue(any(f'/content/{FIELD}{pointer} (not in code):' in e and words in e for e in errors),
                                errors)
        self.assertIn('must be a list', self.errors('prose')[0])
        many = [ack(f'term_{i}') for i in range(MAX_ENTRIES + 1)]
        self.assertIn(f'at most {MAX_ENTRIES}', self.errors(many)[0])

    def test_a_why_is_one_term_s_across_the_proposal(self):
        whys = {}
        self.assertEqual(self.errors([ack('APPROVED', 'kept by the export job')], whys=whys), [])
        other = write_errors(None, {'id': 'n_arc_008', 'content': {'rules': ['CREATED'], FIELD: [
            ack('CREATED', 'Kept by the export job')]}}, whys=whys)
        self.assertTrue(other and 'repeats the why written for n_dom_002 APPROVED' in other[0], other)

    def test_only_what_the_proposal_writes_is_checked(self):
        stored = node({FIELD: [ack('GONE_TERM')]})
        # Unchanged: not checked, even though GONE_TERM is no longer stated.
        self.assertEqual(write_errors(stored, node({'rules': ['other'], FIELD: [ack('GONE_TERM')]})), [])
        # An entry kept as it was is not checked against the vocabulary again; a new one is.
        self.assertEqual(self.errors([ack('GONE_TERM'), ack('CREATED')], before=stored), [])
        self.assertEqual(write_errors(None, node()), [])

    def test_stored_values_are_read_leniently(self):
        terms, malformed = read_acks(node({FIELD: [ack('APPROVED'), {'term': 'CREATED'}, ack('X', '<why>'), 'note']}))
        self.assertEqual(terms, {'APPROVED'})
        self.assertEqual([index for index, _ in malformed], [1, 2, 3])
        self.assertEqual(read_acks(node({FIELD: 'prose'}))[0], set())
        self.assertEqual(read_acks(node({FIELD: 'prose'}))[1][0][0], None)
        self.assertEqual(read_acks(node()), (set(), []))


class CompileTests(ArtifactCase):
    def update(self, node_id, value, suffix='ack', path=f'/content/{FIELD}'):
        current = ModelQuery(self.project).get_node(node_id)
        return {'opId': 'op_' + suffix, 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'keep the design',
                'nodeId': node_id, 'expectedRevision': current['revision'],
                'changes': [{'op': 'add', 'path': path, 'value': value}]}

    def test_an_acknowledgement_is_an_annotation_without_impact(self):
        change, _, _ = self.commit_ops([self.update('n_dom_002', [ack('in_progress')])], 'ack')
        self.assertEqual(change['impacts'], [], 'x-notInCode alone propagates nothing (annotation_only)')
        stored = ModelQuery(self.project).get_node('n_dom_002')
        self.assertEqual((stored['revision'], read_acks(stored)[0]), (4, {'in_progress'}))

    def test_a_bad_entry_is_refused_by_compile_and_validate_proposal_alike(self):
        bad = self.plan([self.update('n_dom_002', [ack('on_hold')])], 'bad')
        refused = rf'op_ack: n_dom_002:content:/content/{FIELD}/0/term \(not in code\)'
        with self.assertRaisesRegex(CompileError, refused):
            compile_proposal(bad, self.project)
        self.assertTrue(any(e.startswith(f'op_ack: n_dom_002:content:/content/{FIELD}/0/term')
                            for e in check_proposal(bad, self.project)['errors']))

    def test_one_why_for_two_nodes_is_refused(self):
        why = 'the code keeps it in a lookup table'
        plan = self.plan([self.update('n_dom_002', [ack('in_progress', why)], 'one'),
                          self.update('n_arc_008', [ack('in_progress', why)], 'two')], 'twice')
        with self.assertRaisesRegex(CompileError, r'op_two: .*repeats the why written for n_dom_002 in_progress'):
            compile_proposal(plan, self.project)
        self.assertTrue(any('repeats the why' in e for e in check_proposal(plan, self.project)['errors']))

    def test_a_stored_malformed_value_does_not_block_other_edits(self):
        path = self.project / 'model/nodes/n_dom_002.json'
        stored = decode_json(path.read_bytes())
        stored['content'][FIELD] = [{'term': 'in_progress'}]
        path.write_bytes(encode_json(stored))
        rename = self.update('n_dom_002', 'Renamed', 'rename', path='/title')
        rename['changes'][0]['op'] = 'replace'
        compile_proposal(self.plan([rename], 'rename'), self.project)

    def test_content_schemas_describes_the_reserved_key(self):
        reserved = ModelQuery(self.project).get_content_schemas(node_id='n_dom_002')['reservedAnnotations'][FIELD]
        self.assertEqual(reserved['schema']['items']['required'], ['term', 'why'])
        self.assertEqual(reserved['schema']['maxItems'], MAX_ENTRIES)
        self.assertEqual(write_errors(None, node({'rules': ['work_order.manager_id'], FIELD: reserved['example']})), [])


if __name__ == '__main__':
    unittest.main()


class RenameTests(unittest.TestCase):
    def test_replacement_is_a_different_identifier_and_only_valid_entries_are_read(self):
        from inspan.core.not_in_code import entry_problems, read_renames
        value = {**ack('manager_id'), 'now': 'assignee_ref'}
        self.assertEqual(entry_problems(value), [])
        for replacement in ('manager_id', 'not an identifier', 'word\n'):
            self.assertTrue(any(path == '/now' for path, _ in entry_problems({**value, 'now': replacement})))
        self.assertEqual(read_renames(node({FIELD: [value, {**value, 'term': 'bad', 'now': 'bad'}]})), {'manager_id': 'assignee_ref'})
