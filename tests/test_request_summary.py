"""The plain summary `inspan approve` and `inspan apply --approve` show before `yes <hash8>` (request_summary)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
from contextlib import redirect_stderr, redirect_stdout
import re
import unittest
from unittest.mock import patch

from project_support import MINIMAL_PROPOSALS, ROOT, minimal_project
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core.apply_engine import prepare_apply
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.request_summary import (KIND_ORDER, SHOWN_OPERATIONS, TEXT, Names, operation_counts, operation_kind, plain_summary,
                                    summary_language)

HOLD = MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json'
STATIC = ROOT / 'src/inspan/gui/static'


def prepared_for(store, proposal=HOLD):
    changeset, _ = compile_proposal(json.loads(proposal.read_text(encoding='utf-8')), store)
    return prepare_apply(store, changeset)


class LanguageTests(unittest.TestCase):
    def test_the_first_variable_that_is_set_decides_and_only_ko_is_korean(self):
        self.assertEqual(summary_language({}), 'en')
        self.assertEqual(summary_language({'LANG': 'ko_KR.UTF-8'}), 'ko')
        self.assertEqual(summary_language({'LANG': 'ko_KR.UTF-8', 'LC_ALL': 'en_US.UTF-8'}), 'en', 'LC_ALL wins over LANG')
        self.assertEqual(summary_language({'LC_ALL': 'C', 'LC_MESSAGES': 'ko_KR'}), 'en')
        self.assertEqual(summary_language({'LC_MESSAGES': 'ko_KR', 'LANG': 'en_US'}), 'ko')
        self.assertEqual(summary_language({'INSPAN_LANG': 'ko', 'LC_ALL': 'en_US.UTF-8'}), 'ko', 'INSPAN_LANG first')
        self.assertEqual(summary_language({'INSPAN_LANG': 'en', 'LANG': 'ko_KR.UTF-8'}), 'en')
        self.assertEqual(summary_language({'INSPAN_LANG': '  ', 'LANG': 'ko'}), 'ko', 'a blank value is not set')

    def test_every_language_has_the_same_keys_and_the_page_has_the_same_kind_words(self):
        def shape(value):
            return {key: shape(item) for key, item in value.items()} if isinstance(value, dict) else None
        self.assertEqual(shape(TEXT['en']), shape(TEXT['ko']))
        self.assertLessEqual(set(KIND_ORDER), set(TEXT['en']['kinds']), 'every counted kind has words')
        for lang in ('en', 'ko'):
            source = (STATIC / f'strings.{lang}.mjs').read_text(encoding='utf-8')
            block = source[source.index('\n  pending: {'):]
            kinds = block[block.index('kinds: {'):block.index('},', block.index('kinds: {'))]
            self.assertEqual(dict(re.findall(r"'([a-z]+\.[a-z]+)': '([^']*)'", kinds)), TEXT[lang]['kinds'], lang)


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.store = minimal_project(self)
        self.prepared = prepared_for(self.store)

    def test_a_request_in_words_names_nodes_by_key_and_title_and_relations_as_sentences(self):
        lines = plain_summary(self.prepared, Names.read(self.prepared), 'ko')
        text = '\n'.join(lines)
        self.assertEqual(lines[0], '무엇을 승인하나요:')
        self.assertIn('이유(Proposal): [샘플 가정] 사건 보류와 보류 해제 전이 및 담당자 알림 요구사항을 추가한다.', text)
        self.assertIn('변경 3건: Node 추가 1, Node 수정 1, 관계 추가 1', text)
        self.assertIn('Node 수정 DOM-002 "사건 상태 전이": 내용: states, transitions', text)
        created = next(op for op in self.prepared['changeSet']['operations'] if op['action'] == 'create' and op['entity'] == 'node')
        key = created['data']['key']
        self.assertIn(f'Node 추가 {key} "사건 보류 시 담당자 알림" (L2 product_requirement): 요약 "{created["data"]["summary"]}"', text)
        self.assertIn(f'관계 추가: {key} "사건 보류 시 담당자 알림" → DOM-002 "사건 상태 전이" — 기댐 (depends_on)', text)
        self.assertIn('승인이 필요한 이유:', text)
        self.assertIn('L1 층은 엄격(strict) 모드라 모든 변경을 사람이 승인합니다', text)
        self.assertRegex(text, r'이 변경 뒤 살펴볼 Node\(영향 후보\): \d+개')
        english = '\n'.join(plain_summary(self.prepared, Names.read(self.prepared), 'en'))
        self.assertIn('3 changes: add Node 1, edit Node 1, add relation 1', english)
        self.assertIn('layer L1 is in strict mode', english)

    def test_titles_and_summaries_show_before_and_after_and_edges_their_ends_from_the_model(self):
        operations = [
            {'id': 'op_t', 'entity': 'node', 'action': 'update', 'targetId': 'n_dom_002', 'expectedRevision': 3,
             'patch': [{'op': 'replace', 'path': '/title', 'value': '사건 상태 전이와 보류'},
                       {'op': 'remove', 'path': '/summary'}, {'op': 'add', 'path': '/content/states/-', 'value': 'x'},
                       {'op': 'replace', 'path': '/content/rules', 'value': []}, {'op': 'replace', 'path': '/type', 'value': 'y'}]},
            {'id': 'op_s', 'entity': 'node', 'action': 'transition', 'targetId': 'n_prd_003', 'expectedRevision': 1,
             'beforeHash': '0' * 64, 'transition': {'from': 'approved', 'to': 'deprecated'}},
        ]
        query_edge = next(iter(Names.read(self.prepared).edges.values()))
        operations.append({'id': 'op_e', 'entity': 'edge', 'action': 'update', 'targetId': query_edge['id'], 'expectedRevision': 1,
                           'patch': [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}]})
        prepared = {**self.prepared, 'changeSet': {**self.prepared['changeSet'], 'operations': operations}}
        names = Names.read(prepared)
        before = names.nodes['n_dom_002']
        text = '\n'.join(plain_summary(prepared, names, 'en'))
        self.assertNotIn('summary', before)  # no before value: only the new one is said
        self.assertIn(f'edit Node DOM-002 "{before["title"]}": title "{before["title"]}" → "사건 상태 전이와 보류"; summary '
                      '(removed); content: states, rules; fields: type', text)
        self.assertIn('move Node to another stage PRD-003 "사건 관리 기능": approved → deprecated', text)
        self.assertIn(f'confirm relation: {names.name(query_edge["from"])} → {names.name(query_edge["to"])}', text)
        self.assertEqual(operation_kind(operations[-1]), 'edge.confirm')

    def test_long_requests_are_cut_and_model_text_cannot_steer_the_terminal(self):
        node = {'id': 'n_long_x', 'key': 'K-1', 'title': 'evil\x1b[2J‮title ' + 'x' * 200, 'layer': 'L2', 'type': 't'}
        operations = [{'id': f'op_{at:03d}', 'entity': 'node', 'action': 'create', 'targetId': f'n_new_{at:03d}',
                       'data': {**node, 'id': f'n_new_{at:03d}', 'key': f'K-{at}'}} for at in range(SHOWN_OPERATIONS + 5)]
        operations.append({'id': 'op_trash', 'entity': 'trash', 'action': 'create', 'targetId': 't_x', 'data': {}})
        prepared = {**self.prepared, 'changeSet': {**self.prepared['changeSet'], 'operations': operations}}
        lines = plain_summary(prepared, Names.read(prepared), 'ko')
        text = '\n'.join(lines)
        self.assertNotIn('\x1b', text)
        self.assertNotIn('‮', text)
        self.assertIn(f'변경 {SHOWN_OPERATIONS + 5}건: Node 추가 {SHOWN_OPERATIONS + 5}', text, 'the trash entry is bookkeeping')
        self.assertIn('  … 외 5개', lines)
        self.assertEqual(sum(1 for line in lines if re.match(r'  \d+\. ', line)), SHOWN_OPERATIONS)
        self.assertTrue(all(len(line) < 200 for line in lines))
        self.assertEqual(operation_counts(operations), {'node.create': SHOWN_OPERATIONS + 5})

    def test_a_store_that_cannot_be_read_leaves_ids_and_never_fails(self):
        prepared = {**self.prepared, 'projectRoot': str(self.store.parent / 'gone' / '.inspan')}
        names = Names.read(prepared)
        self.assertEqual(names.nodes, {})
        text = '\n'.join(plain_summary(prepared, names, 'en'))
        self.assertIn('edit Node n_dom_002', text)
        self.assertIn('add relation: ', text)
        self.assertEqual(plain_summary({'kind': 'prepared_apply'}, None, 'xx')[0], 'What you approve:')
        erasure = plain_summary({'kind': 'prepared_erasure', 'nodeId': 'n_dom_002', 'files': ['a', 'b'],
                                 'approvalRequirement': {'required': True, 'requiredBy': [{'rule': 'always_explicit', 'message': 'm'}]}},
                                Names.read(self.prepared), 'ko')
        self.assertIn('  Node DOM-002 "사건 상태 전이"를 영구히 지웁니다(되돌릴 수 없음). 파일 2개', erasure)
        self.assertIn('    - 수리는 언제나 사람이 터미널에서 승인합니다', erasure)


class PromptTests(unittest.TestCase):
    """The terminal prompt: the summary first, then the request's exact lines, then `yes <hash8>`."""

    def setUp(self):
        self.store = minimal_project(self)
        self.app = self.store.parent
        self.path = self.app / 'hold.prepared.json'
        self.path.write_bytes(encode_json(prepared_for(self.store)))
        self.hash8 = json.loads(self.path.read_text(encoding='utf-8'))['requestHash'][:8]

    def main(self, *argv, stdin='', env=None):
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err), \
                patch.object(cli_apply, 'interactive', return_value=True), patch.dict('os.environ', env or {}, clear=False):
            code = cli.main(list(map(str, argv)))
        return code, out.getvalue(), err.getvalue()

    def test_approve_shows_the_summary_in_the_language_of_the_environment_before_the_exact_lines(self):
        env = {'INSPAN_LANG': 'ko'}
        code, _, err = self.main('approve', self.path, '--by', 'Ada', '--out', self.app / 'a.json', stdin=f'yes {self.hash8}\n', env=env)
        self.assertEqual(code, 0, err)
        self.assertLess(err.index('무엇을 승인하나요:'), err.index('Details:'))
        self.assertLess(err.index('Details:'), err.index('operations ('))
        self.assertLess(err.index('operations ('), err.index(f"Type 'yes {self.hash8}'"))
        self.assertIn('Node 수정 DOM-002 "사건 상태 전이"', err)
        code, _, err = self.main('approve', self.path, '--by', 'Ada', '--out', self.app / 'b.json', stdin=f'yes {self.hash8}\n',
                                 env={'INSPAN_LANG': 'en'})
        self.assertIn('What you approve:', err)
        self.assertIn('edit Node DOM-002', err)

    def test_apply_approve_reads_names_from_its_project(self):
        with patch.object(cli_apply, 'git_user_name', return_value='Ada'):
            code, out, err = self.main('apply', self.path, '--approve', '--approval', self.app / 'hold.approval.json',
                                       '--project', self.app, stdin=f'\nyes {self.hash8}\n', env={'INSPAN_LANG': 'en'})
        self.assertEqual(code, 0, err)
        self.assertIn('edit Node DOM-002 "사건 상태 전이"', err)
        self.assertEqual(json.loads(out)['status'], 'applied')


if __name__ == '__main__':
    unittest.main()
