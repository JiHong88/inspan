"""The answers stage P4 leaves as they were: Focus of a Node, the lists of P2 and P3, the lenses, Home, history, search.

Stage P4 adds routes, list kinds and two search groups, and changes two launchers of Home and one field of a
search row (brief rule 1: every other answer keeps its bytes). KeptBytesTests holds the bodies (`result`, as the
server writes it) of every older answer of two stores to those saved before P4 changed anything:

    tests/fixtures/p4-kept/answers.json

It was first written by `PYTHONPATH=<a tree of b808787>/src python3 tests/test_gui_kept_p4.py --write` before P4
changed any test (this module imports nothing at its top that b808787 lacks; test_gui_home now imports
gui_source, so an older tree needs its own tests beside this file). It was last written by the same command on
the current tree. The same command on a later tree writes what that tree answers, so
`git diff` shows whether an answer moved. What P4 adds is taken out before the comparison, and only that:
Home's launchers `documents` and `changes` (their numbers and what they open are new), the search groups
`change` and `edge`, and the `fileId` of a section row. The later derived Node `standing` field is also
excluded here; the current GUI contracts test it separately, leaving these older field bytes pinned.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import shlex
import sys
import unittest

# _paths puts the src/ beside this tests/ first, so a copy of this file and _paths.py in an older tree's tests/
# answers for that tree; neither PYTHONPATH nor an installed inspan picks the tree.
from project_support import TODOLIST, example_copy
from test_gui_home import HomeCase, stock
from test_gui_review import ARC, DOM, FEAT, PRD, UX, without_standing
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import lens as gui_lens
from inspan.gui import overview as gui_overview
from inspan.core.query import ModelQuery

SAVED = Path(__file__).resolve().parent / 'fixtures/p4-kept/answers.json'
NEW_LAUNCHERS = ('documents', 'changes')  # what they count and open is P4's
NEW_GROUPS = ('change', 'edge')  # the search groups P4 adds
OLD_SEARCH_KINDS = ('node', 'file', 'section')
SEARCHES = ('a', 'feature', 'src', 'rule', 'notes', 'goal workflow', 'zzz')
LISTS = [{'kind': 'nodes'}, {'kind': 'nodes', 'row': 'L1', 'col': 'L0', 'mark': 'confirmed'}, {'kind': 'nodes', 'row': 'L6', 'mark': 'none'},
         {'kind': 'features'}, {'kind': 'features', 'code': 'unconfirmed'}, {'kind': 'features', 'code': 'confirmed'},
         {'kind': 'rules'}, {'kind': 'rules', 'judgement': 'deviates'}, {'kind': 'gaps'}, {'kind': 'gaps', 'gap': 'isolated'},
         {'kind': 'gaps', 'gap': 'suggested_only'}, {'kind': 'gaps', 'gap': 'missing'}, {'kind': 'workflows'}, {'kind': 'workflows', 'breaks': 'some'},
         {'kind': 'workflows', 'breaks': 'none'}, {'kind': 'suggested'}, {'kind': 'suggested', 'row': 'L6', 'col': 'L2'}, {'kind': 'broken'},
         {'kind': 'files', 'rule': 'n_rule_a'}, {'kind': 'files', 'rule': 'n_rule_a', 'judgement': 'deviates'}, {'kind': 'files', 'rule': FEAT},
         *({'kind': 'ids', 'item': item} for item in ('badRuns', 'noTests', 'noRun', 'runsUnchecked', 'noCode', 'isolated', 'quality', 'findings',
                                                     'withoutSchema')),
         {'kind': 'reach', 'node': DOM, 'dir': 'down'}, {'kind': 'reach', 'node': FEAT, 'dir': 'up'},
         {'kind': 'reach', 'node': DOM, 'dir': 'down', 'layer': 'L6', 'mark': 'confirmed'},
         {'kind': 'nodes', 'offset': '3', 'limit': '4'}, {'kind': 'features', 'offset': '50'}]


def _body(value):
    return gui_api.json_body(value).decode('utf-8')


def _without_p4(kind, result):
    """The answer without what P4 adds to it (nothing at b808787)."""
    if kind == 'home':
        result = {**result, 'launchers': [launcher for launcher in result['launchers'] if launcher['key'] not in NEW_LAUNCHERS]}
    elif kind == 'search':
        groups = []
        for group in result['groups']:
            if group['kind'] in NEW_GROUPS:
                continue
            if group['kind'] == 'section':
                group = {**group, 'rows': [{key: value for key, value in row.items() if key != 'fileId'} for row in group['rows']]}
            groups.append(group)
        result = {**result, 'groups': groups}
    return without_standing(result)


def _normal(case, text):
    """Name the project folder `<app>` however an answer spells it.

    A command line quotes the folder when it holds a character a shell reads
    (`shlex.quote`: a space, or a Windows drive and backslashes), and the JSON
    body doubles each backslash, so every spelling is replaced, longest first.
    """
    paths = {str(case.app), os.path.realpath(case.app)}
    forms = {form for path in paths for form in (shlex.quote(path), path)}
    spelled = forms | {_body(form)[1:-1] for form in forms}
    for form in sorted(spelled, key=len, reverse=True):
        text = text.replace(form, '<app>')
    return text


def model_answers(case):
    """{name: [[request, body]]} of the answers of P1 to P3 on the store of `stock` with the ledger of `sourced_model`."""
    stock(case.project)
    bulk, _ = case.sourced_model()
    case.ctx.bulk, case.ctx.bulk_cache = bulk, case.bulk_cache
    query = ModelQuery(case.project)
    nodes, files = sorted(query.nodes), sorted(query.artifacts)
    found = {}
    put = lambda name, request, result: found.setdefault(name, []).append([request, _normal(case, _body(_without_p4(name, result)))])  # noqa: E731
    for node_id in nodes:
        put('focus', node_id, gui_focus.focus_node(case.ctx, node_id)['result'])
    for node_id in (DOM, PRD, UX, ARC, FEAT, 'n_rule_a', 'n_feat_d'):
        for side, groups in gui_focus.GROUPS.items():
            for group in groups:
                put('group', [node_id, side, group], gui_focus.focus_group(case.ctx, node_id, side, group, '1', '3')['result'])
        for direction in ('up', 'down'):
            put('reach', [node_id, direction], gui_lens.focus_reach(case.ctx, node_id, direction)['result'])
    for node_id in ('n_rule_a', 'n_rule_old', 'n_rule_prose'):
        put('rule', node_id, gui_lens.focus_rule(case.ctx, node_id)['result'])
    for artifact_id in files:
        put('file', artifact_id, gui_lens.focus_file(case.ctx, artifact_id)['result'])
        for group in gui_lens.FILE_GROUPS:
            put('fileGroup', [artifact_id, group], gui_lens.focus_file_group(case.ctx, artifact_id, group)['result'])
    document = case.rules['fileId']
    lists = [*LISTS, {'kind': 'ids', 'item': 'document', 'file': document}, {'kind': 'ids', 'item': 'document', 'file': document, 'row': 'L2'}]
    change_ids = sorted(path.stem for path in (case.project / 'changes').glob('*.json'))
    lists += [{'kind': 'ids', 'item': 'change', 'change': change_id} for change_id in change_ids]
    for arguments in lists:
        put('list', arguments, gui_find.find_list(case.ctx, dict(arguments), case.overview, bulk, case.bulk_cache)['result'])
    put('home', 'bulk', gui_find.home_payload(case.ctx, bulk, case.bulk_cache)['result'])
    put('home', 'none', gui_find.home_payload(case.ctx, None, None)['result'])
    for text in SEARCHES:
        put('search', [text], gui_api.search_payload(case.ctx, text)['result'])
        for kind in OLD_SEARCH_KINDS:
            put('search', [text, kind], gui_api.search_payload(case.ctx, text, '2', kind, None, '1')['result'])
        put('search', [text, 'L6'], gui_api.search_payload(case.ctx, text, None, None, 'L6')['result'])
    return found


def history_answers(case):
    """{name: [[request, body]]} of GET /api/history and /api/history/{id} on a copy of tests/fixtures/todolist."""
    project = example_copy(case, TODOLIST)
    case.project, case.app = project, project.parent
    case.ctx = gui_api.GuiContext(project)
    query = ModelQuery(project)
    found = {}
    put = lambda name, request, result: found.setdefault(name, []).append([request, _normal(case, _body(result))])  # noqa: E731
    pages = [(None, None, None, None, None), (None, None, None, '1', '1'), (None, None, None, '100', '0')]
    pages += [(node_id, None, None, None, None) for node_id in sorted(query.nodes)]
    pages += [(None, 'node', node_id, None, None) for node_id in sorted(query.nodes)[:5]]
    pages += [(None, 'edge', edge_id, None, None) for edge_id in sorted(query.edges)[:5]]
    for request in pages:
        put('history', list(request), gui_api.history_list(case.ctx, *request)['result'])
    for path in sorted((project / 'changes').glob('*.json')):
        put('trace', path.stem, gui_api.history_trace(case.ctx, path.stem)['result'])
    return found


def kept_answers():
    """Every saved answer, each store in its own case (the cases clean up their folders)."""
    found = {}
    for build in (model_answers, history_answers):
        case = HomeCase('setUp')
        case.setUp()
        try:
            found.update(build(case))
        finally:
            case.doCleanups()
    return found


class KeptBytesTests(unittest.TestCase):
    maxDiff = None

    def test_every_answer_of_an_earlier_stage_has_the_bytes_it_had_before_p4(self):
        saved = json.loads(SAVED.read_text(encoding='utf-8'))
        found = kept_answers()
        self.assertEqual(sorted(found), sorted(saved))
        for name in saved:
            self.assertEqual(len(found[name]), len(saved[name]), name)
            for (request, body), (saved_request, saved_body) in zip(found[name], saved[name]):
                self.assertEqual(request, saved_request, name)
                self.assertEqual(body, saved_body, (name, request))


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        SAVED.parent.mkdir(parents=True, exist_ok=True)
        SAVED.write_text(json.dumps(kept_answers(), ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        print(SAVED)
    else:
        unittest.main()
