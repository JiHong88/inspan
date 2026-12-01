"""A small store with a ledger and a history that hold every case stage P4 shows (tests/test_gui_source.py, test_gui_history.py).

`source_store(case)` works on the minimal copy of a test_gui_review.ReviewCase (`case.project`, `case.app`) and goes
through Core's own compile, prepare, apply, rollback and recovery, so every record is one Core wrote. Below the
application it writes `sources/`: a design document DESIGN.md of a preamble and eight headed parts, a second one
GUIDE.md of four parts, three rule documents rules/api.md, rules/front.md and rules/mobile.md of one part each and a
code file src/cart.ts (one whole-file section), their scan index and a ledger with:

- b_one (prop_one, reflected): 담기 and 빼기. Its ChangeSet creates n_cited (citing 담기), n_plain (citing nothing:
  approximate) and registers sources/src/cart.ts bound to n_cited, the Artifact operation citing 빼기 and 담기 (n_cited
  is exact for 빼기 through the file only; 담기 is its own citation that the file cites too). The draft linked to it asked q_same (blocking) and q_one (the ledger keeps them).
- b_two (prop_two, reflected): 결제. Its ChangeSet updates n_cited citing 결제: n_cited is named by two batches.
  Its draft asked q_same too (not blocking): one question ID in two Proposals.
- b_rules (prop_rules, reflected): the three rule documents, shaped as the dataset's batch of three rule documents.
  Its ChangeSet (`rules_change`) creates the Nodes `front` (citing rules/front.md), `mobile` (rules/mobile.md) and
  `api` (rules/api.md), a batch of several documents whose first document in path order made one of its Nodes only,
  and the Edge `rejected` from `front` to `api` (suggested), which the next ChangeSet (prop_reject, `reject`) rejects:
  a ChangeSet that created an Edge that is rejected now, as the dataset has three.
- b_three (prop_never, not_applied): 배송, batched. 반품, 쿠폰, 알림 are decided reference, excluded, deferred; 통계
  and the preamble stay pending.
- b_rev (prop_rev, reverted): the code file. Its ChangeSet creates n_rev; a rollback ChangeSet reverts it.
- b_four (unlinked), b_five (withdrawn after a link to prop_gone), b_fail (prop_fail, status_failed: a ChangeSet
  record of status failed, which no journal holds): GUIDE.md's first three parts; its fourth stays pending.

Outside the ledger: prop_manual creates n_manual (no batch expects it), prop_review links n_cited to UX with the
review sourceRefs `gui:review/s_one` and `gui:note:…` (a review ChangeSet), prop_auto creates the draft n_auto
without approval (approval not_required), prop_crash is an attempt rolled back by recovery, prop_journal's
ChangeSet file is deleted after its apply (the committed journal's copy answers). Last, prop_turn moves n_plain from
draft to review (its record's last write is a lifecycle transition) and n_manual goes to the trash and back (its last
write is a restore): the five actions that write a Node's record are all in the history but repair, which no
Proposal makes. Returns a dict of the IDs.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from unittest.mock import patch

from inspan.core import apply_engine as engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.resources import SCHEMA_VERSION
from inspan.intake.ledger import decide, expected_change_set_id, ledger_init, link_batch, make_batch, withdraw_batch
from inspan.core.model_store import decode_json, encode_json, pending_transactions
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.code.scanner import inventory_index, scan_inventory

UX, ARC = 'n_ux_005', 'n_arc_008'
DESIGN = ('# 설계\n\n머리말 본문\n'
          + ''.join(f'\n## {name}\n\n{name} 본문\n' for name in ('담기', '빼기', '결제', '배송', '반품', '쿠폰', '알림', '통계')))
GUIDE = '# 안내\n' + ''.join(f'\n## 안내 {name}\n\n{name} 본문\n' for name in ('하나', '둘', '셋', '넷'))
RULES = ('api', 'front', 'mobile')  # rules/<name>.md, one part `규칙 <name>` each, in path order
NOTE = 'gui:note:이 연결은 나중에 다시 본다'
REJECTED = '규칙끼리 기대는 연결은 거절되었다'  # the reason of the rejected Edge


class Crash(BaseException):
    """Raised inside an apply to stop it half way, as a crash would."""


def _proposal(proposal_id, operations, questions=()):
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready', 'summary': f'Fixture {proposal_id}',
            'operations': operations, 'questions': list(questions)}


def _create(name, layer, refs=None):
    node = {'layer': layer, 'type': 'note', 'title': f'A {name} Node', 'content': {'description': name}}
    return {'opId': f'op_{name}', 'action': 'create_node', 'tempId': f'tmp:{name}', 'basis': 'source_explicit', 'reason': f'Create {name}',
            'node': node, **({'sourceRefs': refs} if refs else {})}


def _apply(project, proposal, approval=True):
    change, meta = compile_proposal(proposal, project)
    prepared = prepare_apply(project, change)
    given = {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'fixture reviewer',
             'approvedAt': '2026-11-10T00:00:00Z'} if approval else None
    result = apply_changeset(project, prepared, given) if given else apply_changeset(project, prepared)
    return result['changeSetId'], meta['temporaryIds']


def _approved(project, prepared):
    """Apply a ChangeSet Core prepared, with the fixture's approval; its ID."""
    return apply_changeset(project, prepared, {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'fixture reviewer',
                                               'approvedAt': '2026-11-10T00:00:00Z'})['changeSetId']


def source_store(case):
    """Build the store of the module text in `case.project`; returns {name: ID} of what it made."""
    project, app = case.project, case.app
    folder = app / 'sources'
    (folder / 'src').mkdir(parents=True)
    (folder / 'DESIGN.md').write_text(DESIGN, encoding='utf-8')
    (folder / 'GUIDE.md').write_text(GUIDE, encoding='utf-8')
    (folder / 'src' / 'cart.ts').write_text('export function addItem() {}\n', encoding='utf-8')
    (folder / 'rules').mkdir()
    for name in RULES:
        (folder / 'rules' / f'{name}.md').write_text(f'# 규칙 {name}\n\n{name} 본문\n', encoding='utf-8')
    index = inventory_index(scan_inventory(folder))
    sections = {}
    for section in index['sections']:
        sections[section['headingPath'][-1] if section['headingPath'] else section['path']] = section['id']
    found = {'sections': sections, 'files': {item['path']: item['fileId'] for item in index['files']}}
    ledger = ledger_init(index, project, no_skeleton=True)
    batches = (('b_one', ['담기', '빼기']), ('b_two', ['결제']), ('b_three', ['배송']), ('b_rev', ['src/cart.ts']),
               ('b_four', ['안내 하나']), ('b_five', ['안내 둘']), ('b_fail', ['안내 셋']), ('b_rules', [f'규칙 {name}' for name in RULES]))
    for batch_id, names in batches:
        ledger, _ = make_batch(ledger, index, section_ids=[sections[name] for name in names], batch_id=batch_id)
    asked = {'prop_one': [{'id': 'q_same', 'text': f'{sections["담기"]} 몇 개까지 담는가?', 'blocking': True, 'relatedOpIds': ['op_cited']},
                          {'id': 'q_one', 'text': '빼기는 되돌릴 수 있는가?', 'blocking': False}],
             'prop_two': [{'id': 'q_same', 'text': '결제 수단은 무엇인가?', 'blocking': False}]}
    for batch_id, proposal_id in (('b_one', 'prop_one'), ('b_two', 'prop_two'), ('b_three', 'prop_never'), ('b_rev', 'prop_rev'),
                                  ('b_five', 'prop_gone'), ('b_fail', 'prop_fail'), ('b_rules', 'prop_rules')):
        ledger = link_batch(ledger, batch_id, proposal_id, proposal=_proposal(proposal_id, [], asked.get(proposal_id, ())))
    ledger = withdraw_batch(ledger, 'b_five', reason='Not wanted', at='2026-11-10T00:00:00Z', project=project)
    for name, state in (('반품', 'reference'), ('쿠폰', 'excluded'), ('알림', 'deferred')):
        ledger = decide(ledger, index, sections[name], state, reason=f'{name} is {state}', actor='fixture')
    artifact = {'opId': 'op_file', 'action': 'create_artifact', 'basis': 'user_explicit', 'reason': 'Register the cart', 'tempId': 'tmp:file',
                'sourceRefs': [f'{sections["빼기"]} the removal', f'{sections["담기"]} the rule'],
                'artifact': {'path': 'sources/src/cart.ts', 'bindings': [{'nodeId': 'tmp:cited', 'relation': 'implements', 'status': 'confirmed',
                                                                          'reason': 'Implements the cart'}]}}
    one, made = _apply(project, _proposal('prop_one', [_create('cited', 'L2', [f'{sections["담기"]} the rule']), _create('plain', 'L0'), artifact]))
    found.update(cited=made['tmp:cited'], plain=made['tmp:plain'], file=made['tmp:file'], one=one)
    update = {'opId': 'op_update', 'action': 'update_node', 'nodeId': found['cited'], 'expectedRevision': 1, 'basis': 'source_explicit',
              'reason': 'Pay', 'sourceRefs': [f'{sections["결제"]} pay'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': 'A cited Node that pays'}]}
    found['two'], _ = _apply(project, _proposal('prop_two', [update]))
    rules = [_create(name, 'L3', [f'{sections[f"규칙 {name}"]} the rule']) for name in ('front', 'mobile', 'api')]
    rules.append({'opId': 'op_rule_link', 'action': 'link_nodes', 'basis': 'inferred', 'reason': REJECTED, 'from': 'tmp:front', 'to': 'tmp:api',
                  'type': 'depends_on'})
    found['rules_change'], made = _apply(project, _proposal('prop_rules', rules))
    found.update({name: made[f'tmp:{name}'] for name in RULES})
    edge = next(edge for edge in ModelQuery(project).edges.values() if edge['from'] == found['front'])
    found['rejected'] = edge['id']
    reject = {'opId': 'op_reject', 'action': 'update_edge', 'edgeId': edge['id'], 'expectedRevision': edge['revision'], 'basis': 'user_explicit',
              'reason': 'Reject the rule link', 'changes': [{'op': 'replace', 'path': '/status', 'value': 'rejected'}]}
    found['reject'], _ = _apply(project, _proposal('prop_reject', [reject]))
    found['rev_change'], made = _apply(project, _proposal('prop_rev', [_create('rev', 'L4', [f'scan:{found["files"]["src/cart.ts"]}'])]))
    found['rev'] = made['tmp:rev']
    rollback = prepare_rollback(project, found['rev_change'], 'Undo the code Node')
    found['revert'] = apply_changeset(project, rollback, {'status': 'approved', 'requestHash': rollback['requestHash'], 'approvedBy': 'fixture reviewer',
                                                          'approvedAt': '2026-11-10T00:00:00Z'})['changeSetId']
    found['manual_change'], made = _apply(project, _proposal('prop_manual', [_create('manual', 'L3')]))
    found['manual'] = made['tmp:manual']
    link = {'opId': 'op_link', 'action': 'link_nodes', 'basis': 'inferred', 'reason': 'Cited rests on UX', 'from': found['cited'], 'to': UX,
            'type': 'depends_on', 'sourceRefs': ['gui:review/s_one', NOTE]}
    found['review'], _ = _apply(project, _proposal('prop_review', [link]))
    config = decode_json((project / 'config.json').read_bytes())
    config['approval'] = {'defaultMode': 'balanced'}
    (project / 'config.json').write_bytes(encode_json(config))
    found['auto_change'], made = _apply(project, _proposal('prop_auto', [_create('auto', 'L5')]), approval=False)
    found['auto'] = made['tmp:auto']
    change, _ = compile_proposal(_proposal('prop_crash', [_create('crash', 'L5')]), project)
    prepared = prepare_apply(project, change)
    write, calls = engine.write_file, []

    def crashing(*args):
        write(*args)
        calls.append(args)
        if len(calls) == 2:
            raise Crash()
    with patch.object(engine, 'write_file', crashing):
        try:
            apply_changeset(project, prepared, {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'fixture reviewer',
                                                'approvedAt': '2026-11-10T00:00:00Z'})
        except Crash:
            pass
    recover_transaction(project, pending_transactions(project)[0])
    found['crash'] = change['id']
    found['journal'], made = _apply(project, _proposal('prop_journal', [_create('journaled', 'L1')]))
    found['journaled'] = made['tmp:journaled']
    (project / 'changes' / f'{found["journal"]}.json').unlink()
    failed, _ = compile_proposal(_proposal('prop_fail', [_create('failed', 'L5')]), project)
    failed['status'] = 'failed'
    (project / 'changes' / f'{failed["id"]}.json').write_bytes(encode_json(failed))
    found['failed'] = failed['id']
    assert failed['id'] == expected_change_set_id('prop_fail')
    plain = ModelQuery(project).get_node(found['plain'])
    turn = {'opId': 'op_turn', 'action': 'transition_node', 'basis': 'user_explicit', 'reason': 'Review the plain Node', 'nodeId': plain['id'],
            'expectedRevision': plain['revision'], 'fromLifecycle': plain['lifecycle'], 'toLifecycle': 'review'}
    found['transition'], _ = _apply(project, _proposal('prop_turn', [turn]))
    found['delete'] = _approved(project, prepare_node_deletion(project, found['manual']))
    trashed = next(entry for entry in ModelQuery(project).get_trash() if entry['node']['id'] == found['manual'])
    found['restore'] = _approved(project, prepare_node_restore(project, trashed['id']))
    work = app / 'work'
    work.mkdir()
    found['ledger'], found['index'] = work / 'ledger.json', work / 'index.json'
    found['ledger'].write_bytes(encode_json(ledger))
    found['index'].write_bytes(encode_json(index))
    found['bulk'] = (found['ledger'], found['index'])
    found['nodes'] = sorted(ModelQuery(project).nodes)
    return found
