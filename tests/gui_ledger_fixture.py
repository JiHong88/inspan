"""Generated sources at the caps of stage P4: a test helper for the server's tests and the Overview's.

    from gui_ledger_fixture import ledger_fixture
    made = ledger_fixture(store)            # store: the `.inspan` folder of a project copy (project_support.example_copy)
    made['bulk']                            # (ledger path, index path): what `inspan gui --ledger --index` is given

Below the application folder (the store's parent) it writes `documents` design documents under a deep folder
of long Korean names (`docs/…/문서_0001.md`, a path of about 300 characters), each of `sections` headed parts
whose headings are long Korean texts, and their scan index (`scanner.scan_inventory` and `inventory_index`, as
`inspan scan index` makes it: the index has at most 2,000 files). The ledger (`ledger.ledger_init`, then one
batch record per `batch_sections` counted sections, Core's most being 500) links every batch to a Proposal;
the first batch holds `questions` recorded questions of `question_chars` characters each (half of them
blocking; Core keeps at most 500 a batch and 20,000 characters a text) and two long assumptions. One ChangeSet
record of the first batch's Proposal (applied, approved) creates `nodes` Nodes of long Korean titles, each
citing one section of that batch in its sourceRefs, and their Node records are written beside it: one
ChangeSet of thousands of operations, thousands of Nodes from one batch. The other batches stay not applied.

Options for the answers that must be cut (all off by default): `wide` makes the first Node cite one section in each of
that many documents of the first batch (Core takes 50 sourceRefs at most: a Source lens of more document groups than
its lines); `crowd` makes that many more Nodes cite the first section too (a document of many Nodes); `guess` makes
the last Node cite nothing, with a title that shares words with the headings (an approximate Node with a best
section); `actions` writes a second applied ChangeSet record (`actionsChangeSet`, an hour later) of one operation on
six Nodes for each Node action named (update, transition, restore, delete): an entry of more operation groups (the
Node records are left as they are, and the ChangeSet of `nodes` operations keeps exactly those).

Nothing goes through compile and apply (thousands of operations would take minutes); the records are of the
shapes Core's schemas take, and Core reads them as it reads any store (the ChangeSet has no journal, so the
history lists it as `not_recorded`). Returns {bulk, ledger, index, batches, sections, nodes, changeSet, actionsChangeSet,
proposal}.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json

from inspan.intake import ledger as ledger_module
from inspan.core.resources import SCHEMA_VERSION
from inspan.core.model_store import encode_json
from inspan.code.scanner import inventory_index, scan_inventory

FOLDER = '아주_긴_설계_문서_폴더_이름_'  # one part of the deep folder; the path repeats it
TITLE = '창고 입고 검수 결과를 확인하고 예외 수량을 조정하는 화면에서 담당자가 승인 요청을 보낸다 '  # a long Korean title, repeated
HEADING = '입고 예정 목록과 실제 도착 수량이 다를 때 처리하는 절차와 승인 기준에 관한 설명 '
GUESS = '입고 예정 목록과 실제 도착 수량 처리'  # the title of the `guess` Node: words of every heading
QUESTION = '이 수량 차이를 누가 승인하는가? 승인 기준은 무엇인가? '
ASSUMPTION = '검수 담당자는 하루에 한 번 차이 목록을 확인한다고 가정한다. '
CHANGE_TIME = '2026-11-01T09:00:00Z'


def _long(text, chars):
    return (text * (chars // len(text) + 1))[:chars].strip()


def ledger_fixture(store, *, documents=2000, sections=2, batch_sections=500, nodes=2000, questions=300, question_chars=20000,
                   title_chars=200, depth=12, wide=0, crowd=0, guess=False, actions=()):
    store = store.resolve()
    app = store.parent
    folder = app.joinpath('docs', *(f'{FOLDER}{level:02d}' for level in range(depth)))
    folder.mkdir(parents=True)
    heading = _long(HEADING, 120)
    for number in range(documents):
        parts = [f'# 문서 {number:04d}\n\n머리말 {number}\n']
        parts += [f'\n## {heading} {number:04d}-{part}\n\n본문 {number}.{part}\n' for part in range(sections)]
        (folder / f'문서_{number:04d}.md').write_text(''.join(parts), encoding='utf-8')
    index = inventory_index(scan_inventory(app))
    ledger = ledger_module.ledger_init(index, store, no_skeleton=True)
    units = ledger_module._units(index)  # the sections the ledger counts
    counted = [section['id'] for section in index['sections'] if section['id'] in units]
    batches = []
    for start in range(0, len(counted), batch_sections):
        number = len(batches)
        batch_id, proposal_id = f'b_gen_{number:03d}', f'prop_gen_{number:03d}'
        batch = {'batchId': batch_id, 'sectionIds': counted[start:start + batch_sections], 'priorityRefs': [], 'chars': 0,
                 'proposalId': proposal_id, 'revision': number + 2}
        if number == 0:
            batch['questions'] = [{'id': f'q_gen_{item:03d}', 'text': _long(QUESTION, question_chars), 'blocking': item % 2 == 0,
                                   'relatedOpIds': [f'op_gen_{item:04d}']} for item in range(questions)]
            batch['assumptions'] = [_long(ASSUMPTION, question_chars)] * 2
        batches.append(batch)
    ledger.update(batches=batches, revision=len(batches) + 1)
    ledger = ledger_module._checked(ledger)
    first = batches[0]
    change_id = ledger_module.expected_change_set_id(first['proposalId'])
    title = _long(TITLE, title_chars)
    homes = {}  # the first section of each document of the first batch, in the batch's order
    files = {section['id']: section['fileId'] for section in index['sections']}
    for section_id in first['sectionIds']:
        homes.setdefault(files[section_id], section_id)
    operations, made = [], []
    for item in range(nodes):
        node_id = f'n_gen_{item:04d}'
        made.append(node_id)
        guessed = guess and item == nodes - 1
        node = {'schemaVersion': SCHEMA_VERSION, 'id': node_id, 'key': f'GEN-{item + 1:04d}', 'layer': f'L{item % 7}', 'type': 'note',
                'title': GUESS if guessed else f'{title[:title_chars - 6]} {item:04d}', 'revision': 1, 'lifecycle': 'draft',
                'content': {'description': f'생성 {item}'}}
        (store / 'model' / 'nodes' / f'{node_id}.json').write_bytes(encode_json(node))
        refs = ([] if guessed else list(homes.values())[:wide] if item == 0 and wide else [first['sectionIds'][0]] if 0 < item <= crowd
                else [first['sectionIds'][item % len(first['sectionIds'])]])
        operations.append({'id': f'op_gen_{item:04d}', 'entity': 'node', 'action': 'create', 'targetId': node_id, 'data': node,
                           **({'sourceRefs': refs} if refs else {})})
    acted = []
    for action in actions:
        for item in range(nodes - 7, nodes - 1):  # six Nodes the options above leave alone
            node_id = made[item]
            node = json.loads((store / 'model' / 'nodes' / f'{node_id}.json').read_text(encoding='utf-8'))
            op = {'id': f'op_{action}_{item:04d}', 'entity': 'node', 'action': action, 'targetId': node_id}
            if action == 'update':
                op.update(expectedRevision=1, patch=[{'op': 'replace', 'path': '/lifecycle', 'value': 'draft'}])
            elif action == 'transition':
                op.update(expectedRevision=1, beforeHash='a' * 64, transition={'from': 'draft', 'to': 'review'})
            elif action == 'restore':
                op.update(data=node, sourceTrashId=f't_gen_{item:04d}')
            else:
                op.update(expectedRevision=1)
            acted.append(op)
    change = {'schemaVersion': SCHEMA_VERSION, 'id': change_id, 'status': 'applied',
              'trigger': {'entity': 'external', 'targetId': first['proposalId'], 'reason': _long(TITLE, 600)},
              'operations': operations, 'impacts': [],
              'approval': {'status': 'approved', 'approvedBy': _long('검토자 ', 300), 'approvedAt': CHANGE_TIME, 'approvedVia': 'interactive_tty'},
              'validation': {'status': 'unverified'}, 'createdAt': CHANGE_TIME, 'appliedAt': CHANGE_TIME}
    (store / 'changes' / f'{change_id}.json').write_bytes(encode_json(change))
    acted_id = None
    if acted:
        acted_id = ledger_module.expected_change_set_id(f'{first["proposalId"]}_actions')
        later = CHANGE_TIME.replace('T09:', 'T10:')
        record = {**change, 'id': acted_id, 'operations': acted, 'createdAt': later, 'appliedAt': later,
                  'trigger': {**change['trigger'], 'targetId': f'{first["proposalId"]}_actions'},
                  'approval': {**change['approval'], 'approvedAt': later}}
        (store / 'changes' / f'{acted_id}.json').write_bytes(encode_json(record))
    work = app / 'work'
    work.mkdir(exist_ok=True)
    ledger_path, index_path = work / 'ledger.json', work / 'index.json'
    ledger_path.write_bytes(encode_json(ledger))
    index_path.write_bytes(encode_json(index))
    return {'bulk': (ledger_path, index_path), 'ledger': ledger, 'index': index, 'batches': [batch['batchId'] for batch in batches],
            'sections': counted, 'nodes': made, 'changeSet': change_id, 'actionsChangeSet': acted_id, 'proposal': first['proposalId']}
