"""Proposal-time advice on Node text: a summary first, the detail restated, never a pasted source section.

summary_warnings: a create_node without a summary, a summary over SUMMARY_MAX_CHARS, or one that repeats the title or
content.description warns (never errors) in validate-proposal and compile alike. verbatim_warnings: with a section index,
Node text at least VERBATIM_MIN_CHARS wide (Hangul counts two) that lies VERBATIM_SHARE or more inside a cited section
warns; examples, parameters, appliesTo and x-* keys are copied on purpose; uncited, unknown and unreadable sections are
not compared. Either check lists at most ADVICE_LINES lines and counts the rest in one line.
The validate-proposal, compile and change commands take --index without --inventory for this check.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.validate_proposal import (ADVICE_LINES, SUMMARY_MAX_CHARS, VERBATIM_MIN_CHARS, check_proposal,
                                      summary_warnings, verbatim_warnings)
from project_support import MINIMAL_PROPOSALS, minimal_project
from test_bulk_where_decide import run

RESOLVED = MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json'
POLICY = ('Refunds are allowed within thirty days of delivery when the item is unused, in its original packaging, '
          'and the customer shows the receipt or the order number.')
RESTATED = 'A refund needs an unused item in its box, proof of purchase and a request made at most 30 days after delivery.'


def proposal(*operations, refs=()):
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_summary_check', 'status': 'ready',
            'summary': 's', 'sourceRefs': list(refs), 'questions': [], 'operations': list(operations)}


def create(node, op_id='op_rule', refs=()):
    op = {'opId': op_id, 'action': 'create_node', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:' + op_id[3:],
          'node': node}
    if refs:
        op['sourceRefs'] = list(refs)
    return op


def rule(**fields):
    return {'layer': 'L1', 'type': 'business_rule', 'title': 'Refund window', 'summary': 'Unused items can be refunded for a month.',
            'content': {'description': 'When a delivered order may be refunded.'}, **fields}


class SummaryWarningTests(unittest.TestCase):
    def test_a_created_node_without_a_summary_warns_and_one_with_a_summary_does_not(self):
        node = rule()
        del node['summary']
        self.assertEqual(summary_warnings(proposal(create(node))), [
            "op_rule: tmp:rule has no summary; add one or two sentences in the user's language that say what the Node "
            'decides (the summary is shown first, content as its detail)'])
        self.assertEqual(summary_warnings(proposal(create(rule()))), [])
        self.assertEqual(check_proposal(proposal(create(node)))['status'], 'passed')  # advice, never an error

    def test_a_long_summary_and_one_that_repeats_the_title_or_description_warn(self):
        long = summary_warnings(proposal(create(rule(summary='x' * (SUMMARY_MAX_CHARS + 1)))))
        self.assertEqual(long, [f'op_rule: tmp:rule summary is {SUMMARY_MAX_CHARS + 1} characters; keep it to one or two '
                                f'sentences (at most {SUMMARY_MAX_CHARS}) and move the detail into content'])
        self.assertEqual(summary_warnings(proposal(create(rule(summary='x' * SUMMARY_MAX_CHARS)))), [])
        title = summary_warnings(proposal(create(rule(summary='  refund\nWINDOW '))))
        self.assertEqual(title, ['op_rule: tmp:rule summary repeats its title; say in one or two sentences what the Node decides'])
        same = summary_warnings(proposal(create(rule(summary='When a delivered order may be refunded.'))))
        self.assertEqual(same, ['op_rule: tmp:rule summary repeats its content.description; say in one or two sentences '
                                'what the Node decides'])

    def test_an_update_is_checked_only_when_it_sets_the_summary_and_a_repair_is_not_checked(self):
        update = {'opId': 'op_edit', 'action': 'update_node', 'basis': 'inferred', 'reason': 'r', 'nodeId': 'n_dom_002',
                  'expectedRevision': 3, 'changes': [{'op': 'replace', 'path': '/title', 'value': 'Case states'}]}
        self.assertEqual(summary_warnings(proposal(update)), [])
        update['changes'].append({'op': 'add', 'path': '/summary', 'value': 'case STATES'})
        self.assertEqual(summary_warnings(proposal(update)), [
            'op_edit: n_dom_002 summary repeats its title; say in one or two sentences what the Node decides'])
        repair = {'opId': 'op_fix', 'action': 'replace_node', 'basis': 'inferred', 'reason': 'r',
                  'path': 'model/nodes/n_dom_002.json', 'baseFileHash': '0' * 64, 'node': {'title': 'x'}}
        self.assertEqual(summary_warnings(proposal(repair)), [])
        self.assertEqual(summary_warnings({'operations': ['not an operation', {'action': 'create_node'}]}), [])

    def test_a_large_batch_lists_the_first_lines_and_counts_the_rest(self):
        node = rule()
        del node['summary']
        warnings = summary_warnings(proposal(*[create(dict(node), op_id=f'op_n{i:02d}') for i in range(ADVICE_LINES + 3)]))
        self.assertEqual(len(warnings), ADVICE_LINES + 1)
        self.assertTrue(warnings[ADVICE_LINES - 1].startswith(f'op_n{ADVICE_LINES - 1:02d}: '), warnings)
        self.assertEqual(warnings[-1], '3 more Node summary warnings; fix the ones above and validate again')

    def test_validate_proposal_and_compile_report_the_same_summary_warnings(self):
        project = minimal_project(self)
        obj = json.loads(RESOLVED.read_text(encoding='utf-8'))
        del obj['operations'][1]['node']['summary']
        report = check_proposal(obj, project)
        self.assertEqual(report['status'], 'passed')
        self.assertIn('op_notify: tmp:notify_requirement has no summary', ' '.join(report['warnings']))
        _, metadata = compile_proposal(copy.deepcopy(obj), project)
        self.assertEqual(len(metadata['warnings']), len(report['warnings']))
        self.assertEqual([w for w in metadata['warnings'] if 'summary' in w], [w for w in report['warnings'] if 'summary' in w])


class VerbatimCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.write('docs/plan.md', f'# Plan\n\nIntro.\n\n## Refunds\n\n- {POLICY}\n\n## Shipping\n\nShipping is free above 50 EUR.\n')
        self.index = build_index(classify_by_rules(scan_folder(self.root / 'docs'), ['**=design'], actor='u'))
        self.sections = {tuple(s['headingPath']): s['id'] for s in self.index['sections']}
        self.refunds, self.shipping = self.sections[('Plan', 'Refunds')], self.sections[('Plan', 'Shipping')]

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def check(self, node, refs=None, top=()):
        return verbatim_warnings(proposal(create(node, refs=refs if refs is not None else [f'{self.refunds} refunds']),
                                          refs=top), self.index)


class VerbatimTests(VerbatimCase):
    def test_text_that_repeats_a_cited_section_warns_with_its_pointer_and_share(self):
        warnings = self.check(rule(content={'description': POLICY}))
        self.assertEqual(warnings, [f'op_rule: /content/description repeats 100% of {self.refunds} verbatim; restate it in '
                                    'the schema fields and keep the section in sourceRefs'])
        nested = self.check(rule(content={'description': 'd', 'conditions': [{'when': POLICY.upper() + ' ok'}]}))
        self.assertEqual(len(nested), 1)
        self.assertIn('/content/conditions/0/when repeats', nested[0])

    def test_restated_short_or_uncited_text_does_not_warn(self):
        self.assertEqual(self.check(rule(content={'description': RESTATED})), [])
        self.assertLess(len('Refunds are allowed within thirty days of delivery'), VERBATIM_MIN_CHARS)
        self.assertEqual(self.check(rule(content={'description': 'Refunds are allowed within thirty days of delivery'})), [])
        self.assertEqual(self.check(rule(content={'description': POLICY}), refs=[f'{self.shipping}']), [])
        self.assertEqual(self.check(rule(content={'description': POLICY}), refs=['demo:user-answer']), [])
        # Without operation citations the Proposal's own sourceRefs are compared.
        self.assertEqual(len(self.check(rule(content={'description': POLICY}), refs=[], top=[self.refunds])), 1)

    def test_a_pasted_korean_sentence_counts_by_width_and_many_copies_collapse_into_a_count(self):
        sentence = '고객은 상품을 받은 날로부터 14일 안에 환불을 요청할 수 있으며, 이때 상품은 사용하지 않은 상태로 원래 포장과 함께 돌려보내야 한다.'
        self.assertLess(len(sentence), VERBATIM_MIN_CHARS)  # fewer letters than the English bar, twice as wide
        self.write('docs/plan.md', f'# Plan\n\n## 환불\n\n{sentence}\n')
        index = build_index(classify_by_rules(scan_folder(self.root / 'docs'), ['**=design'], actor='u'))
        section = next(s['id'] for s in index['sections'] if s['headingPath'] == ['Plan', '환불'])
        warnings = verbatim_warnings(proposal(create(rule(content={'description': sentence}), refs=[section])), index)
        self.assertEqual(len(warnings), 1)
        self.assertIn('/content/description repeats 100%', warnings[0])
        many = [create(rule(content={'description': sentence}), op_id=f'op_r{i:02d}', refs=[section]) for i in range(25)]
        warnings = verbatim_warnings(proposal(*many), index)
        self.assertEqual(len(warnings), ADVICE_LINES + 1)
        self.assertEqual(warnings[-1], '5 more strings repeat a cited section verbatim; fix the ones above and validate again')

    def test_examples_parameters_applies_to_and_annotations_are_copied_on_purpose(self):
        content = {'description': 'd', 'examples': [{'given': POLICY, 'expect': 'refund'}],
                   'parameters': [{'name': 'window', 'value': 30, 'unit': 'days', 'description': POLICY}],
                   'appliesTo': [POLICY], 'x-source': POLICY}
        self.assertEqual(self.check(rule(content=content)), [])

    def test_unknown_and_unreadable_sections_are_named_once_and_not_compared(self):
        warnings = self.check(rule(content={'description': POLICY}), refs=['sec_0000000000000000 other', self.refunds])
        self.assertEqual(len(warnings), 2)
        self.assertEqual(warnings[1], 'sourceRefs name sections this index does not have, so they were not compared for '
                                      'copied text: sec_0000000000000000')
        self.write('docs/plan.md', 'changed\n')
        warnings = self.check(rule(content={'description': POLICY}))
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith(f'{self.refunds} was not compared for copied text: '), warnings)


class VerbatimCLITests(VerbatimCase):
    def test_compile_and_change_preserve_index_only_verbatim_advice(self):
        obj = proposal(create(rule(content={'description': POLICY}), refs=[self.refunds]))
        project = minimal_project(self)
        report = check_proposal(obj, project, index=self.index)
        expected = [line for line in report['warnings'] if 'verbatim' in line]
        self.assertEqual(len(expected), 1)
        _, metadata = compile_proposal(obj, project, index=self.index)
        self.assertEqual([line for line in metadata['warnings'] if 'verbatim' in line], expected)
        path, index = self.root / 'p.json', self.root / 'index.json'
        path.write_bytes(encode_json(obj))
        index.write_bytes(encode_json(self.index))
        code, out, err = run('compile', path, '--project', project, '--index', index)
        self.assertEqual(code, 0, err)
        self.assertEqual([line for line in json.loads(out)['compileInfo']['warnings'] if 'verbatim' in line], expected)
        code, out, err = run('change', path, '--project', project, '--index', index, '--format', 'json')
        from inspan.cli.apply import CHANGE_APPROVAL
        self.assertEqual(code, CHANGE_APPROVAL, err or out)
        result = json.loads(out)
        self.assertEqual([line for line in result['compileWarnings'] if 'verbatim' in line], expected)
        self.assertEqual([line for line in result['validation']['warnings'] if 'verbatim' in line], expected)

    def test_validate_proposal_takes_a_design_index_without_an_inventory(self):
        path = self.root / 'p.json'
        path.write_bytes(encode_json(proposal(create(rule(content={'description': POLICY}), refs=[self.refunds]))))
        index = self.root / 'index.json'
        index.write_bytes(encode_json(self.index))
        project = minimal_project(self)
        code, out, err = run('validate-proposal', path, '--project', project, '--index', index)
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual((report['status'], report['errors']), ('passed', []))
        self.assertEqual(len([w for w in report['warnings'] if 'verbatim' in w]), 1)
        self.assertNotIn('inventory', report)
        code, out, err = run('validate-proposal', path, '--project', project)
        self.assertEqual(code, 0, err)
        self.assertEqual([w for w in json.loads(out)['warnings'] if 'verbatim' in w], [])


if __name__ == '__main__':
    unittest.main()
