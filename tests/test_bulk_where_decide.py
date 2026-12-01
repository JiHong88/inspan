"""bulk status --summary and per-classification progress, decide for many sections, bulk where, brief notes."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unicodedata
import unittest


from inspan.cli import main as cli
from inspan.core.bulk_input import BulkInputError, build_index, classify_by_rules, scan_folder
from inspan.intake.ledger import decide, decide_many, ledger_init, make_batch
from inspan.core.model_store import encode_json
from inspan.core.project import init_project

DESIGN = 'arc/04_설계_구성안.md'


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


def nfd(text):
    return unicodedata.normalize('NFD', text)


class BulkWhereDecideTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = self.root / 'app'
        self.app.mkdir()
        init_project(self.app)
        folder = self.root / 'docs'
        for sub in ('arc', 'ref', 'other'):
            (folder / sub).mkdir(parents=True)
        (folder / DESIGN).write_text('# 설계 구성안\n\n## <a id="access"></a>접근 권한\n권한 규칙.\n\n### 관리자 권한\n관리자만 삭제한다.\n\n'
                                     '## <a id="archive"></a>보관 정책\n완료 항목만 보관한다.\n', encoding='utf-8')
        for sub in ('ref', 'other'):
            (folder / sub / 'notes.md').write_text('# 메모\n현장 관찰.\n\n## 둘\n둘째.\n', encoding='utf-8')
        self.index = build_index(classify_by_rules(scan_folder(folder), ['**=reference', 'arc/**=design'], actor='u'))
        self.ledger = ledger_init(self.index, self.app)
        self.by_title = {(s['path'], s['headingPath'][-1] if s['headingPath'] else ''): s for s in self.index['sections']}
        self.access = self.by_title[(DESIGN, '접근 권한')]
        self.admin = self.by_title[(DESIGN, '관리자 권한')]
        self.archive = self.by_title[(DESIGN, '보관 정책')]
        self.paths = {name: self.root / f'{name}.json' for name in ('index', 'l1', 'l2', 'l3', 'brief', 'proposal')}
        self.save('index', self.index)
        self.save('l1', self.ledger)

    def save(self, name, value):
        self.paths[name].write_bytes(encode_json(value))

    def json_of(self, *args):
        code, out, err = run(*args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def error_of(self, *args):
        code, out, err = run(*args)
        self.assertEqual((code, out), (2, ''))
        return json.loads(err)['error']

    def reflect_access_batch(self):
        """Batch the access group, link a two-Node Proposal, compile, prepare, approve and apply it."""
        p = self.paths
        self.json_of('bulk', 'batch', p['l1'], '--index', p['index'], '--group', self.access['id'], '--id', 'b_access',
                     '--brief-out', p['brief'], '--out', p['l2'])
        self.save('proposal', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_where_access', 'status': 'ready',
            'summary': 'Access', 'questions': [], 'operations': [
                {'opId': f'op_{n}', 'action': 'create_node', 'tempId': f'tmp:{n}', 'basis': 'source_explicit', 'reason': 'batch',
                 'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title}}}
                for n, title in (('goal_a', '기록 정리'), ('goal_b', '관리자 권한 삭제'))]})
        self.json_of('bulk', 'link', p['l2'], 'b_access', '--proposal-file', p['proposal'], '--out', p['l3'])
        plan, prepared, approval = self.root / 'plan.json', self.root / 'prepared.json', self.root / 'approval.json'
        self.json_of('--project', self.app, 'compile', p['proposal'], '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        return {n['title']: n['id'] for n in self.json_of('--project', self.app, 'list')}

    # 4. status --summary and progressByClassification
    def test_status_summary_omits_sections_and_counts_by_classification(self):
        nodes = self.reflect_access_batch()
        self.assertEqual(len(nodes), 2)
        full = self.json_of('bulk', 'status', self.paths['l3'], '--index', self.paths['index'])
        short = self.json_of('bulk', 'status', self.paths['l3'], '--index', self.paths['index'], '--summary')
        self.assertIn('sections', full)
        self.assertNotIn('sections', short)
        self.assertEqual({k: v for k, v in full.items() if k != 'sections'}, short)
        zero = {'pending': 0, 'batched': 0, 'reflected': 0, 'reference': 0, 'excluded': 0, 'deferred': 0}
        self.assertEqual(full['progressByClassification'],
                         {'design': {'total': 3, **zero, 'reflected': 2, 'pending': 1},
                          'reference': {'total': 4, **zero, 'pending': 4}})
        self.assertEqual(full['progress']['total'], 7)
        catalog = self.root / 'catalog.json'
        catalog.write_bytes(encode_json(scan_folder(self.root / 'docs')))
        self.assertEqual(self.error_of('bulk', 'status', catalog, '--summary')['code'], 'INVALID_CATALOG')

    # 5. decide for many
    def test_decide_many_sections_and_files_in_one_revision(self):
        p = self.paths
        notes = [s['id'] for s in self.index['sections'] if s['path'] == 'ref/notes.md']
        ledger = self.json_of('bulk', 'decide', p['l1'], self.archive['id'], self.admin['id'], self.admin['id'],
                              '--file', nfd('ref/notes.md'), '--file', 'ref/notes.md', '--index', p['index'],
                              '--as', 'reference', '--reason', 'background', '--actor', 'u')
        self.assertEqual(ledger['revision'], 2)
        self.assertEqual([d['sectionId'] for d in ledger['decisions']], [self.admin['id'], self.archive['id'], *notes])
        self.assertEqual({(d['state'], d['revision'], d['reason']) for d in ledger['decisions']}, {('reference', 2, 'background')})
        self.assertEqual(len({d['recordedAt'] for d in ledger['decisions']}), 1)

        single = self.json_of('bulk', 'decide', p['l1'], self.admin['id'], '--index', p['index'], '--as', 'deferred',
                              '--reason', 'later', '--actor', 'u')
        expected = decide(self.ledger, self.index, self.admin['id'], 'deferred', reason='later', actor='u')
        single['decisions'][0]['recordedAt'] = expected['decisions'][0]['recordedAt']
        self.assertEqual(single, expected)  # the single-ID call keeps its shape

        base = ('--index', p['index'], '--as', 'excluded', '--reason', 'r', '--actor', 'u')
        self.assertEqual(self.error_of('bulk', 'decide', p['l1'], *base)['code'], 'INVALID_DECISION')
        self.assertEqual(self.error_of('bulk', 'decide', p['l1'], '--file', 'ref/missing.md', *base)['code'], 'UNKNOWN_FILE')
        title = self.by_title[(DESIGN, '설계 구성안')]  # heading without body: not counted
        self.assertEqual(self.error_of('bulk', 'decide', p['l1'], self.admin['id'], title['id'], *base)['code'], 'UNKNOWN_SECTION')
        with self.assertRaisesRegex(BulkInputError, 'at least one'):
            decide_many(self.ledger, self.index, [], 'reference', reason='r', actor='u')
        design = [self.access['id'], self.admin['id'], self.archive['id']]
        for path in (nfd(DESIGN), DESIGN):  # macOS shells may pass a Korean path in NFD
            with self.subTest(path=path):
                many = decide_many(self.ledger, self.index, [], 'reference', files=[path], reason='r', actor='u')
                self.assertEqual([d['sectionId'] for d in many['decisions']], design)
        ledger = self.json_of('bulk', 'decide', p['l1'], '--file', nfd(DESIGN), *base)
        self.assertEqual([d['sectionId'] for d in ledger['decisions']], design)

    # 6. bulk where
    def test_where_names_sections_by_anchor_suffix_path_or_id_with_ranked_candidates(self):
        nodes = self.reflect_access_batch()
        p = self.paths
        where = ('--index', p['index'], '--ledger', p['l3'])
        full = self.json_of('bulk', 'where', f'{DESIGN}#access', *where)
        for ref in ('04_설계_구성안.md#access', nfd('04_설계_구성안.md#access'), self.access['id']):
            with self.subTest(ref=ref):
                self.assertEqual(self.json_of('bulk', 'where', ref, *where)['sections'], full['sections'])
        self.assertEqual([s['id'] for s in full['sections']], [self.access['id'], self.admin['id']])
        admin = full['sections'][1]
        self.assertEqual((admin['state'], admin['batchIds'], admin['anchor']), ('reflected', ['b_access'], None))
        self.assertTrue(admin['changeSetId'].startswith('chg_'))
        self.assertEqual([c['id'] for c in admin['candidates']], [nodes['관리자 권한 삭제'], nodes['기록 정리']])
        self.assertGreater(admin['candidates'][0]['score'], 0)
        self.assertEqual(admin['candidates'][1]['score'], 0)
        self.assertEqual(set(admin['candidates'][0]), {'id', 'layer', 'type', 'title', 'match', 'changeSetIds', 'score'})
        self.assertEqual(admin['candidates'][0]['changeSetIds'], [admin['changeSetId']])
        self.assertEqual({c['match'] for c in admin['candidates']}, {'text'})  # no operation sourceRefs
        self.assertEqual((admin['edges'], admin['missingEdgeIds']), ([], []))
        self.assertIn('not proven ownership', ' '.join(full['notes']))

        whole = self.json_of('bulk', 'where', DESIGN, *where, '--project', self.app)
        archive = whole['sections'][-1]
        self.assertEqual((archive['id'], archive['state'], archive['candidates']), (self.archive['id'], 'pending', []))
        self.assertEqual(whole['count'], 3)  # the title heading has no body and is not counted
        self.assertEqual(self.json_of('bulk', 'where', 'ref/notes.md', *where)['count'], 2)

        error = self.error_of('bulk', 'where', 'notes.md', *where)
        self.assertEqual(error['code'], 'AMBIGUOUS_PATH')
        self.assertIn('other/notes.md', error['message'])
        self.assertIn('ref/notes.md', error['message'])
        error = self.error_of('bulk', 'where', '04_설계_구성안.md#nope', *where)
        self.assertEqual(error['code'], 'UNKNOWN_SECTION')
        self.assertIn('access', error['message'])
        self.assertEqual(self.error_of('bulk', 'where', 'missing.md', *where)['code'], 'UNKNOWN_FILE')
        self.assertEqual(self.error_of('bulk', 'where', '설계_구성안.md', *where)['code'], 'UNKNOWN_FILE')  # '/' boundary only

    def test_where_reports_nodes_removed_after_the_batch_as_missing(self):
        nodes = self.reflect_access_batch()
        gone = nodes['기록 정리']
        prepared, approval = self.root / 'delete-prepared.json', self.root / 'delete-approval.json'
        request = self.json_of('--project', self.app, 'delete', gone, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T11:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        admin = self.json_of('bulk', 'where', self.admin['id'], '--index', self.paths['index'], '--ledger', self.paths['l3'])
        section = admin['sections'][0]
        self.assertEqual(section['state'], 'reflected')
        self.assertEqual(section['missingNodeIds'], [gone])
        self.assertEqual([c['id'] for c in section['candidates']], [nodes['관리자 권한 삭제']])

    def test_where_splits_path_and_anchor_at_a_hash_that_names_a_file(self):
        folder = self.root / 'hash'
        (folder / 'C#').mkdir(parents=True)
        (folder / 'C#' / 'notes.md').write_text('# 메모\n앞.\n\n## <a id="intro"></a>소개\n소개 본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=reference'], actor='u'))
        index_path, ledger_path = self.root / 'hash-index.json', self.root / 'hash-ledger.json'
        index_path.write_bytes(encode_json(index))
        ledger_path.write_bytes(encode_json(ledger_init(index, self.app)))
        where = ('--index', index_path, '--ledger', ledger_path)
        intro = next(s['id'] for s in index['sections'] if s['anchor'] == 'intro')
        for ref in ('C#/notes.md#intro', 'notes.md#intro'):
            with self.subTest(ref=ref):
                self.assertEqual([s['id'] for s in self.json_of('bulk', 'where', ref, *where)['sections']], [intro])
        self.assertEqual(self.json_of('bulk', 'where', 'C#/notes.md', *where)['count'], 2)
        self.assertEqual(self.error_of('bulk', 'where', 'C#/notes.md#nope', *where)['code'], 'UNKNOWN_SECTION')

    # 7. brief notes
    def test_brief_notes_explain_the_state_snapshot_and_the_role_text(self):
        _, brief = make_batch(self.ledger, self.index, section_ids=[self.archive['id']])
        notes = ' '.join(brief['notes'])
        self.assertIn('snapshot at batch time', notes)
        self.assertIn('priorityRefs[].state', notes)
        # Batch rules live in the Scanner role's sections; the note names its brief and table of contents.
        self.assertIn('inspan agent show scanner --brief', notes)
        self.assertIn('inspan agent show scanner --toc', notes)


if __name__ == '__main__':
    unittest.main()
