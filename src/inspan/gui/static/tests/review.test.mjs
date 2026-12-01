// The Review tab (review.mjs): its rules as functions, and the screen drawn on the stand-in DOM with
// stand-ins for the server, the browser's storage, its address and its timers.
import assert from 'node:assert/strict';
import test from 'node:test';

import { DetailPanel } from '../detail.mjs';
import { keyLetter, localTime } from '../dom.mjs';
import { CHECK_AT_ONCE, DRAFT_KEY, EDGE_TYPES, EVIDENCE_KEPT, EVIDENCE_REST_MS, NOTE_MAX, PAGE, ReviewScreen, SIDE_VIEWS, browserAddress, browserNarrow, browserStorage,
  browserStorageEvents, clampNote, clock, draftCheck, draftCounts, draftKey, draftRead, draftStale, draftWrite, draftedPairCycle, hubGroups, isReviewAddress, laneParts, listParams, parseReviewRoute, resolveScope, reviewAddress, reviewRoute,
  reachValue, toggles, topLane, whyWords } from '../review.mjs';
import { draftParts, prepareState } from '../review-batch.mjs';
import { S } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { failedPanes } from '../wiring.mjs';
import { installDom, installFetch, settled } from './fake-dom.mjs';
import { CONTRACT, answerFaults, requestFaults, routeOf, sample, strict } from './review-contract.mjs';
import { CONTRACT as LENS, reachArgument, reachArgumentFaults } from './lens-contract.mjs';
import { EDIT, EVIDENCE, FLOW_D, FLOW_E, HUB1, HUB2, KEY, PROJECT, QUEUE, REQ_A, REQ_B, REQ_C, SUMMARY, Server, apiError, browserData, cardOf, draftOf, edgeRow, evidenceOf, focusOn, focused, lane, like, linesOf, memory, model, mount, node, opened, pageOf, refusal, refuses, rowOf, seen, shownButtons, spoken, stored, summaryOf, trayOf } from './review-standin.mjs';

// --- the draft ---------------------------------------------------------------------------------------
test('the draft is kept per project and reads back what it wrote; text that is no draft is an empty draft', () => {
  assert.equal(draftKey('/work/app'), 'inspan:review-draft:/work/app');
  assert.notEqual(draftKey('/work/app'), draftKey('/work/other'), 'a GUI started later on the same address for another project has its own draft');
  const storage = memory();
  const draft = new Map([['e_a1', { edgeId: 'e_a1', decision: 'confirm', revision: 3, note: 'seen in the spec' }], ['e_b2', { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }]]);
  assert.equal(draftWrite(storage, KEY, draft), true);
  assert.deepEqual([...draftRead(storage, KEY).values()], [...draft.values()], 'Edge id, decision, the revision the viewer saw, and the note');
  assert.equal(draftRead(storage, draftKey('/work/other')).size, 0);
  assert.equal(draftWrite(storage, KEY, new Map()), true);
  assert.equal(storage.data.has(KEY), false, 'an empty draft leaves nothing behind');

  for (const text of ['not json', '[]', '{"entries":7}', 'null']) assert.equal(draftRead(memory({ [KEY]: text }), KEY).size, 0, text);
  const mixed = memory({ [KEY]: JSON.stringify({ version: 1, entries: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'x' },
    { edgeId: 'e_a1', decision: 'reject', revision: 1 }, { edgeId: 'e_b2', decision: 'approve', revision: 1 }, { edgeId: 7, decision: 'defer', revision: 1 },
    { edgeId: 'e_c3', decision: 'defer', revision: '1' }, null, { edgeId: 'e_d4', decision: 'reopen', revision: 2, note: 9 }] }) });
  assert.deepEqual([...draftRead(mixed, KEY).values()], [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'x' }, { edgeId: 'e_d4', decision: 'reopen', revision: 2, note: '' }],
    'an entry that is not a decision on an Edge is left out; the first entry of an Edge stands');
});

test('a browser that refuses storage gives an empty draft and says that nothing was stored', () => {
  const blocked = { getItem: refuses, setItem: refuses, removeItem: refuses };
  assert.equal(draftRead(blocked, KEY).size, 0);
  assert.equal(draftRead(null, KEY).size, 0, 'no storage object at all');
  assert.equal(draftWrite(blocked, KEY, new Map([['e_a1', { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }]])), false);
  assert.equal(draftWrite(blocked, KEY, new Map()), false);
  assert.equal(draftWrite(null, KEY, new Map()), false);
});

test('a note holds 490 characters at most, counted as the schema that will carry it counts', () => {
  assert.equal(NOTE_MAX, 490);
  assert.equal(clampNote('a'.repeat(490)).length, 490);
  assert.equal(clampNote('a'.repeat(491)).length, 490);
  assert.equal(Array.from(clampNote('가'.repeat(600))).length, 490);
  const astral = clampNote('😀'.repeat(500));
  assert.equal(Array.from(astral).length, 490, 'a character outside the basic plane is one character');
  assert.equal(astral.length, 980, 'and is never cut in half');
  assert.equal(clampNote(undefined), '');
  assert.equal(clampNote(12), '');
});

test('a drafted decision is ok, to be checked again, or gone, by the Edge as the model has it now', () => {
  const entry = (decision, revision = 1) => ({ edgeId: 'e_a1', decision, revision, note: '' });
  for (const decision of ['confirm', 'reject', 'defer']) {
    assert.equal(draftCheck(entry(decision), { status: 'suggested', revision: 1 }), 'ok', decision);
    assert.equal(draftCheck(entry(decision), { status: 'suggested', revision: 2 }), 'changed', decision);
    assert.equal(draftCheck(entry(decision), { status: 'confirmed', revision: 2 }), 'gone', decision);
    assert.equal(draftCheck(entry(decision), { status: 'rejected', revision: 1 }), 'gone', decision);
  }
  assert.equal(draftCheck(entry('reopen'), { status: 'rejected', revision: 1 }), 'ok');
  assert.equal(draftCheck(entry('reopen'), { status: 'rejected', revision: 4 }), 'changed');
  assert.equal(draftCheck(entry('reopen'), { status: 'suggested', revision: 1 }), 'gone', 'somebody reopened it already');
});

test('decisions are counted by kind; a defer is not one of a batch, and an Edge that left the queue is not counted', () => {
  const draft = new Map([['e1', 'confirm'], ['e2', 'confirm'], ['e3', 'reject'], ['e4', 'defer'], ['e5', 'defer'], ['e6', 'defer'], ['e7', 'reopen']]
    .map(([edgeId, decision]) => [edgeId, { edgeId, decision, revision: 1, note: '' }]));
  assert.deepEqual(draftCounts(draft), { confirm: 2, reject: 1, defer: 3, reopen: 1, undefer: 0, batch: 4, total: 7 });
  assert.deepEqual(draftCounts(draft, new Set(['e2', 'e4'])), { confirm: 1, reject: 1, defer: 2, reopen: 1, undefer: 0, batch: 3, total: 5 });
  assert.deepEqual(draftCounts(new Map()), { confirm: 0, reject: 0, defer: 0, reopen: 0, undefer: 0, batch: 0, total: 0 });
  draft.set('e8', { edgeId: 'e8', decision: 'undefer', revision: 1, note: '' });
  assert.deepEqual(draftCounts(draft), { confirm: 2, reject: 1, defer: 3, reopen: 1, undefer: 1, batch: 4, total: 8 }, 'an undefer is no more one of a batch than a defer is');
});

test('[Prepare batch] says why it is off: not in this build when the server does not say gui.edit, --read-only when it says false', () => {
  const parts = draftParts(new Map([['e1', { edgeId: 'e1', decision: 'confirm', revision: 1, note: '' }]]), new Map());
  const state = (edit, strings) => prepareState({ edit, summary: { canPrepare: true, batchMax: 50 }, parts, posting: null }, strings);
  for (const strings of [S, KO]) {
    assert.deepEqual(state(undefined, strings), { off: true, busy: false, why: strings.review.prepareUnavailable });
    assert.deepEqual(state(false, strings), { off: true, busy: false, why: strings.review.prepareEditOff });
    assert.deepEqual(state('yes', strings), { off: true, busy: false, why: strings.review.prepareUnavailable }, 'only the server\'s own true switches it on');
    assert.equal(state(true, strings).off, false);
    assert.notEqual(strings.review.prepareEditOff, strings.review.prepareUnavailable);
  }
  // It says that the server was started with --read-only, and to start inspan gui again without it.
  for (const strings of [S, KO]) {
    assert.match(strings.review.prepareEditOff, /--read-only.*inspan gui.*--read-only/);
    assert.doesNotMatch(strings.review.prepareEditOff, /--edit/);
  }
});

test('a suggested Edge of the queue has three toggles, a rejected one only "reopen", a deferred one only "undefer", a batched one none', () => {
  assert.deepEqual(toggles('queue', 'suggested'), ['confirm', 'reject', 'defer']);
  assert.deepEqual(toggles('rejected', 'rejected'), ['reopen']);
  assert.deepEqual(toggles('queue', 'confirmed'), [], 'an Edge decided elsewhere while its row is on screen');
  assert.deepEqual(toggles('rejected', 'suggested'), []);
  assert.deepEqual(toggles('deferred', 'suggested'), ['undefer'], 'a deferred Edge can only be taken back into the queue');
  assert.deepEqual(toggles('deferred', 'confirmed'), []);
  assert.deepEqual(toggles('batched', 'suggested'), [], 'its batch decided it');
  assert.deepEqual(toggles('batched', 'rejected'), []);
});

// --- the address -------------------------------------------------------------------------------------
test('the forms of a #review address, and what an address that is none of them shows instead', () => {
  const parse = (hash) => parseReviewRoute(hash.replace(/^#/, '').split('/').slice(1));
  assert.deepEqual(parse('#review'), { scope: { kind: 'top' }, miss: null });
  assert.deepEqual(parse('#review/'), { scope: { kind: 'top' }, miss: null });
  assert.deepEqual(parse('#review/pair/L2-L1'), { scope: { kind: 'pair', pair: 'L2-L1' }, miss: null });
  assert.deepEqual(parse('#review/pair/L2-L1/depends_on'), { scope: { kind: 'lane', pair: 'L2-L1', type: 'depends_on' }, miss: null });
  assert.deepEqual(parse('#review/pair/L6-L0/related_to'), { scope: { kind: 'lane', pair: 'L6-L0', type: 'related_to' }, miss: null });
  assert.deepEqual(parse('#review/node/n_01b8d3011a55'), { scope: { kind: 'node', node: 'n_01b8d3011a55' }, miss: null });
  assert.deepEqual(parse('#review/reach/down/n_dom_order/n_ux_cart'), { scope: { kind: 'reach', dir: 'down', target: 'n_dom_order', node: 'n_ux_cart' }, miss: null },
    'the review entry of a break: the way of a reach from its target to a Node');
  assert.deepEqual(parse('#review/reach/up/n_ux_cart/n_dom_order'), { scope: { kind: 'reach', dir: 'up', target: 'n_ux_cart', node: 'n_dom_order' }, miss: null });
  assert.deepEqual(parse('#review/view/rejected'), { scope: { kind: 'view', view: 'rejected' }, miss: null });
  assert.deepEqual(parse('#review/view/deferred'), { scope: { kind: 'view', view: 'deferred' }, miss: null });
  assert.deepEqual(parse('#review/view/batched'), { scope: { kind: 'view', view: 'batched' }, miss: null }, 'the batches and the Edges they hold');
  assert.deepEqual(parse('#review/batch/20261110T013000Z-1a2b3c4d'), { scope: { kind: 'batch', id: '20261110T013000Z-1a2b3c4d' }, miss: null }, 'the card of one batch');

  assert.deepEqual(parse('#review/pair/L7-L1'), { scope: { kind: 'top' }, miss: 'pair' }, 'layers are L0 to L6');
  assert.deepEqual(parse('#review/pair/L2'), { scope: { kind: 'top' }, miss: 'pair' });
  assert.deepEqual(parse('#review/pair'), { scope: { kind: 'top' }, miss: 'pair' });
  assert.deepEqual(parse('#review/pair/L2-L1/likes'), { scope: { kind: 'pair', pair: 'L2-L1' }, miss: 'type' }, 'the pair still shows');
  assert.deepEqual(parse('#review/node/x'), { scope: { kind: 'top' }, miss: 'node' }, 'not an ID');
  assert.deepEqual(parse('#review/node/a b c'), { scope: { kind: 'top' }, miss: 'node' });
  for (const hash of ['#review/reach', '#review/reach/down', '#review/reach/down/n_abc', '#review/reach/sideways/n_abc/n_def', '#review/reach/Down/n_abc/n_def',
    '#review/reach/down/x/n_def', '#review/reach/down/n_abc/n.def', `#review/reach/down/n_abc/${'a'.repeat(81)}`]) {
    assert.deepEqual(parse(hash), { scope: { kind: 'top' }, miss: 'reach' }, `${hash}: a direction and two Node IDs, or nothing of it`);
  }
  assert.deepEqual(parse('#review/view/queue'), { scope: { kind: 'top' }, miss: 'view' }, 'the queue is #review itself');
  assert.deepEqual(parse('#review/view/applied'), { scope: { kind: 'top' }, miss: 'view' });
  assert.deepEqual(parse('#review/batch'), { scope: { kind: 'view', view: 'batched' }, miss: 'batch' }, 'no batch is named: the batches');
  assert.deepEqual(parse('#review/batch/x'), { scope: { kind: 'view', view: 'batched' }, miss: 'batch' }, 'not a session id');
  assert.deepEqual(parse(`#review/batch/${'a'.repeat(58)}`), { scope: { kind: 'view', view: 'batched' }, miss: 'batch' });
  assert.deepEqual(parse('#review/batch/a..b'), { scope: { kind: 'view', view: 'batched' }, miss: 'batch' });
  assert.deepEqual(parse('#review/lane/3'), { scope: { kind: 'top' }, miss: 'form' });
  // An address of the tab with parts too many shows what it names without them, and says so in words of its own.
  assert.deepEqual(parse('#review/batch/20261110T013000Z-1a2b3c4d/x'), { scope: { kind: 'batch', id: '20261110T013000Z-1a2b3c4d' }, miss: 'extra' });
  assert.deepEqual(parse('#review/pair/L2-L1/depends_on/7'), { scope: { kind: 'lane', pair: 'L2-L1', type: 'depends_on' }, miss: 'extra' }, 'what follows a whole address is not part of it');
  assert.deepEqual(parse('#review/node/n_abc/extra'), { scope: { kind: 'node', node: 'n_abc' }, miss: 'extra' });
  assert.deepEqual(parse('#review/reach/down/n_abc/n_def/2'), { scope: { kind: 'reach', dir: 'down', target: 'n_abc', node: 'n_def' }, miss: 'extra' });
  assert.deepEqual(parse('#review/view/rejected/2'), { scope: { kind: 'view', view: 'rejected' }, miss: 'extra' });
  assert.deepEqual(parse('#review/pair/L2-L1/likes/7'), { scope: { kind: 'pair', pair: 'L2-L1' }, miss: 'type' }, 'a part that cannot be shown is said first');
  for (const miss of ['pair', 'type', 'node', 'reach', 'view', 'form', 'batch']) for (const strings of [S, KO]) assert.equal(typeof strings.review.routeMiss[miss], 'string', miss);
  for (const strings of [S, KO]) {
    for (const kind of ['top', 'lane', 'pair', 'node', 'reach', 'view', 'batch']) {
      const said = strings.review.routeMiss.extra(strings.review.routeShown[kind]);
      assert.ok(said.includes(strings.review.routeShown[kind]) && !said.includes('undefined'), `${kind}: the message says what is shown`);
    }
    assert.notEqual(strings.review.routeMiss.extra(strings.review.routeShown.lane), strings.review.routeMiss.form, 'not the message of an address that is none of the tab');
  }

  for (const scope of [{ kind: 'top' }, { kind: 'pair', pair: 'L3-L0' }, { kind: 'lane', pair: 'L3-L0', type: 'verifies' }, { kind: 'node', node: 'n_abc' }, { kind: 'view', view: 'rejected' },
    { kind: 'reach', dir: 'down', target: 'n_abc', node: 'n_def' }, { kind: 'reach', dir: 'up', target: 'n_def', node: 'n_abc' }, { kind: 'view', view: 'deferred' }, { kind: 'view', view: 'batched' }, { kind: 'batch', id: '20261110T013000Z-1a2b3c4d' }]) {
    assert.deepEqual(parse(reviewAddress(scope)), { scope, miss: null }, reviewAddress(scope));
    assert.equal(reviewAddress(scope), scope.kind === 'top' ? '#review' : `#review/${reviewRoute(scope)}`);
  }
  assert.equal(reviewAddress({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' }), '#review/pair/L2-L1/depends_on');
  assert.equal(reviewAddress({ kind: 'view', view: 'batched' }), '#review/view/batched');
  // The address a break row carries (lens-contract.json `values.addresses.review`) is one this tab writes.
  const said = LENS.values.addresses.review;
  assert.equal(reviewAddress({ kind: 'reach', dir: 'down', target: 'n_dom_order', node: 'n_ux_cart' }), '#review/reach/down/n_dom_order/n_ux_cart');
  assert.equal(said.replace(/\{(\w+)\}/g, (_, part) => ({ dir: 'down', target: 'n_dom_order', id: 'n_ux_cart' })[part]), '#review/reach/down/n_dom_order/n_ux_cart', said);
  assert.equal(reviewAddress({ kind: 'batch', id: '20261110T013000Z-1a2b3c4d' }), '#review/batch/20261110T013000Z-1a2b3c4d');
  assert.equal(listParams({ kind: 'batch', id: '20261110T013000Z-1a2b3c4d' }, []), null, 'a card lists no Edges');
  assert.deepEqual(listParams({ kind: 'view', view: 'batched' }, [], 50), { kind: 'suggested_edges', view: 'batched', limit: 50, offset: 50 });
  assert.equal(isReviewAddress('#review'), true);
  assert.equal(isReviewAddress('#review/pair/L2-L1'), true);
  assert.equal(isReviewAddress('#reviewer'), false);
  assert.equal(isReviewAddress('#flow/n_review'), false);
  assert.equal(isReviewAddress(''), false);
});

test('a lane or a pair the model has no Edge for gives way to the nearest thing it has', () => {
  const lanes = summaryOf(model()).result.lanes;
  assert.deepEqual(resolveScope({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' }, lanes), { scope: { kind: 'lane', pair: 'L2-L1', type: 'depends_on' }, miss: null });
  assert.deepEqual(resolveScope({ kind: 'lane', pair: 'L1-L0', type: 'depends_on' }, lanes), { scope: { kind: 'lane', pair: 'L1-L0', type: 'depends_on' }, miss: null },
    'a finished lane is a lane');
  assert.deepEqual(resolveScope({ kind: 'lane', pair: 'L2-L1', type: 'verifies' }, lanes), { scope: { kind: 'pair', pair: 'L2-L1' }, miss: 'type' });
  assert.deepEqual(resolveScope({ kind: 'lane', pair: 'L5-L4', type: 'depends_on' }, lanes), { scope: { kind: 'top' }, miss: 'pair' });
  assert.deepEqual(resolveScope({ kind: 'pair', pair: 'L5-L4' }, lanes), { scope: { kind: 'top' }, miss: 'pair' });
  assert.deepEqual(resolveScope({ kind: 'pair', pair: 'L3-L2' }, lanes), { scope: { kind: 'pair', pair: 'L3-L2' }, miss: null });
  for (const scope of [{ kind: 'top' }, { kind: 'node', node: 'n_x1' }, { kind: 'view', view: 'deferred' }]) assert.deepEqual(resolveScope(scope, []), { scope, miss: null });
});

test('one page of the list is 50 rows of the lane, pair, Node or list shown; a bare #review is the first lane with rows left', () => {
  assert.equal(PAGE, 50);
  const lanes = summaryOf(model()).result.lanes;
  assert.equal(topLane(lanes).id, 'L2-L1-depends_on');
  assert.deepEqual(listParams({ kind: 'top' }, lanes), { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, pair: 'L2-L1', type: 'depends_on' });
  // the server's place decides, not the position in the array
  const second = lanes.map((item) => ({ ...item, place: item.place === 1 ? 2 : item.place === 2 ? 1 : item.place }));
  assert.equal(listParams({ kind: 'top' }, second).pair, 'L3-L1');
  assert.equal(listParams({ kind: 'top' }, lanes.map((item) => ({ ...item, remaining: 0, place: null }))), null, 'nothing is left: nothing to ask for');
  assert.equal(listParams({ kind: 'top' }, []), null);
  assert.deepEqual(listParams({ kind: 'lane', pair: 'L3-L2', type: 'related_to' }, lanes, 100),
    { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 100, pair: 'L3-L2', type: 'related_to' });
  assert.deepEqual(listParams({ kind: 'pair', pair: 'L3-L2' }, lanes), { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, pair: 'L3-L2' });
  assert.deepEqual(listParams({ kind: 'node', node: 'n_hub1' }, lanes), { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, node: 'n_hub1' });
  // The review entry of a break asks with `reach` alone: never with pair, type or node.
  const reach = { kind: 'reach', dir: 'up', target: 'n_flowd', node: 'n_hub1' };
  assert.deepEqual(listParams(reach, lanes, 50), { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 50, reach: 'up.n_flowd.n_hub1' });
  assert.equal(reachValue(reach), reachArgument('up', 'n_flowd', 'n_hub1'), 'in the form lens-contract.json holds');
  assert.deepEqual([reachArgumentFaults(listParams(reach, lanes)), requestFaults('/api/find', listParams(reach, lanes))], [[], []]);
  assert.deepEqual(listParams({ kind: 'view', view: 'rejected' }, lanes, 50), { kind: 'suggested_edges', view: 'rejected', limit: 50, offset: 50 });
  assert.deepEqual(laneParts('L2-L1-depends_on'), { from: 'L2', to: 'L1', type: 'depends_on' });
  assert.deepEqual(laneParts('L6-L5-constrained_by'), { from: 'L6', to: 'L5', type: 'constrained_by' });
});

// --- grouping, flags -----------------------------------------------------------------------------------
test('rows are grouped under their hub as they come: neighbours only, never moved or merged', () => {
  const rows = [['e9', 'h1', 'A'], ['e2', 'h1', 'A'], ['e5', 'h2', 'A'], ['e1', 'h1', 'A'], ['e7', 'h1', 'B'], ['e3', 'h1', 'B']]
    .map(([id, hub, lane]) => ({ id, hub, lane, to: { id: hub, key: hub.toUpperCase() } }));
  const groups = hubGroups(rows);
  assert.deepEqual(groups.map((group) => [group.lane, group.hub, group.rows.map((row) => row.id)]),
    [['A', 'h1', ['e9', 'e2']], ['A', 'h2', ['e5']], ['A', 'h1', ['e1']], ['B', 'h1', ['e7', 'e3']]],
  'a hub that comes back heads a second group; the same hub in another lane is another group');
  assert.equal(groups[0].node, rows[0].to, 'the group head is the hub Node of its first row');
  assert.deepEqual(groups.flatMap((group) => group.rows), rows, 'every row once, in the order given');
  assert.deepEqual(hubGroups([]), []);
});

test('the "why here" words follow the server\'s codes in their order, each at the level it speaks of, and a code this build does not know stays visible', () => {
  const row = { why: ['propagates', 'hub_gain', 'gain'], hubGain: 7, gain: 2 };
  assert.deepEqual(whyWords(row, 'lane', S), [S.review.why.propagates], 'the same for every row of the lane');
  assert.deepEqual(whyWords(row, 'hub', S), [S.review.why.hub_gain(7)], 'the same for every row of the hub');
  assert.deepEqual(whyWords(row, 'row', S), [S.review.why.gain(2)], 'the row\'s own');
  // A row that shows its impact pill has said its own gain by it: the same number is not written twice.
  assert.deepEqual(whyWords(row, 'row', S, { pill: true }), []);
  assert.deepEqual(['lane', 'hub'].map((level) => whyWords(row, level, S, { pill: true })), [[S.review.why.propagates], [S.review.why.hub_gain(7)]],
    'the pill is the row\'s word alone: the lane\'s and the hub\'s stand in their heads as before');
  assert.match(S.review.why.hub_gain(7), /\+7/);
  assert.match(S.review.why.gain(2), /\+2/);
  assert.deepEqual(whyWords({ why: ['related_last'] }, 'lane', KO), [KO.review.why.related_last]);
  const later = { why: ['related_last', 'later_rule', 'gain', 'newer_rule'], gain: 1 };
  assert.deepEqual(whyWords(later, 'row', S), ['later_rule', S.review.why.gain(1), 'newer_rule'], 'a code this build does not know is said on the row, in its place');
  assert.deepEqual(whyWords(later, 'row', S, { pill: true }), ['later_rule', 'newer_rule'], 'and stays there beside the pill, which stands for `gain` alone');
  assert.equal(['lane', 'hub', 'row'].flatMap((level) => whyWords(later, level, S)).length, 4, 'every code is said once, at one level');
  for (const level of ['lane', 'hub', 'row']) assert.deepEqual(whyWords({}, level, S), []);
  // Korean names what grows by the word the flag beside it uses (영향 +N), as docs/gui.md does (영향 이득).
  assert.match(KO.review.why.hub_gain(19), /영향 \+19/);
  assert.match(KO.review.why.gain(13), /영향 \+13/);
  assert.match(KO.review.gain(13), /영향 \+13/);
  // The pill says in its tooltip, in both languages, that its number places the row inside its hub.
  assert.match(S.review.gainTitle, /places the row inside its hub/);
  assert.match(KO.review.gainTitle, /허브 안에서 행은 이 값이 큰 순서로/);
});

test('confirming a row closes a cycle only when the server says so and the reverse Edge is confirmed or drafted to be', () => {
  const row = (cycle, status = 'suggested') => ({ id: 'e1', reverse: { id: 'e2', type: 'depends_on', status, cycle } });
  const draft = (...entries) => new Map(entries.map(([edgeId, decision]) => [edgeId, { edgeId, decision }]));
  assert.equal(draftedPairCycle(row(true), draft(['e1', 'confirm'], ['e2', 'confirm'])), true);
  assert.equal(draftedPairCycle(row(true, 'confirmed'), draft(['e1', 'confirm'])), true, 'the reverse is confirmed already');
  assert.equal(draftedPairCycle(row(true), draft(['e1', 'confirm'])), false);
  assert.equal(draftedPairCycle(row(true), draft(['e1', 'confirm'], ['e2', 'reject'])), false);
  assert.equal(draftedPairCycle(row(true), draft(['e1', 'defer'], ['e2', 'confirm'])), false);
  assert.equal(draftedPairCycle(row(false), draft(['e1', 'confirm'], ['e2', 'confirm'])), false, 'a related_to pair is no dependency cycle');
  assert.equal(draftedPairCycle({ id: 'e1', reverse: null }, draft(['e1', 'confirm'])), false);
  // Several Edges run the other way: each of them counts, as the server marks each (`reverseOthers`).
  const several = { id: 'e1', reverse: { id: 'e2', type: 'depends_on', status: 'suggested', cycle: true },
    reverseOthers: [{ id: 'e3', type: 'constrained_by', status: 'suggested', cycle: true }, { id: 'e4', type: 'related_to', status: 'confirmed', cycle: false }] };
  assert.equal(draftedPairCycle(several, draft(['e1', 'confirm'], ['e3', 'confirm'])), true, 'the second counterpart is drafted "confirm"');
  assert.equal(draftedPairCycle(several, draft(['e1', 'confirm'], ['e3', 'reject'])), false, 'a confirmed related_to Edge the other way closes nothing');
  assert.equal(draftedPairCycle({ ...several, reverseOthers: [{ ...several.reverseOthers[0], status: 'confirmed' }] }, draft(['e1', 'confirm'])), true);
});

// --- the screen: entering, lanes ---------------------------------------------------------------------
test('entering opens the lane that comes first, 50 rows a page, and the tab carries the number left', async (t) => {
  const ui = mount(t);
  assert.equal(ui.server.calls.length, 0, 'nothing is read before the tab or its number is wanted');
  ui.screen.show();
  assert.deepEqual(ui.server.calls.map((call) => call.path), ['/api/review/summary'], 'the first lane is not known before the summary is');
  assert.equal(ui.root.querySelector('.rv-list').getAttribute('aria-busy'), 'true');
  await ui.server.flush();
  assert.deepEqual(ui.server.asked('/api/find').map((call) => call.params), [{ kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, pair: 'L2-L1', type: 'depends_on' }]);
  assert.equal(ui.tab.textContent, 'Review 6');
  assert.deepEqual(ui.tab.children.map((child) => [child.className, child.textContent]), [['rv-badge', '6']], 'the number is a count badge of its own: digits alone, no sign before them');
  assert.equal(ui.tab.getAttribute('aria-label'), S.review.tabLabel(6));
  assert.equal(ui.tab.scrolledTo, 1, 'the open tab stays in sight when its number makes it wider (a narrow tab bar scrolls sideways)');
  assert.equal(ui.nav.hash, '#review', 'the address stays #review: it names "the first lane", whichever that is');
  assert.deepEqual([ui.nav.pushed, ui.nav.replaced], [[], []]);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
  assert.equal(ui.root.querySelector('.rv-list').getAttribute('aria-busy'), 'false', 'the rows are here: the list is no longer said to be busy');
  assert.equal(ui.root.dataset.pane, 'list');
});

test('the number on the tab is read without the tab being open, and the list only when it is', async (t) => {
  const ui = mount(t);
  ui.page.open = false;
  ui.screen.count();
  ui.screen.count();
  await ui.server.flush();
  assert.deepEqual(ui.server.calls.map((call) => call.path), ['/api/review/summary']);
  assert.equal(ui.tab.textContent, 'Review 6');
  assert.equal(ui.tab.scrolledTo, undefined, 'the tab bar is not moved under a viewer who is on another tab');
  ui.screen.count();
  assert.equal(ui.server.calls.length, 1, 'once per reading of the model');
  ui.page.open = true;
  ui.screen.show();
  await ui.server.flush();
  assert.deepEqual(ui.server.calls.map((call) => call.path), ['/api/review/summary', '/api/find']);
});

test('lanes stand in the server\'s order with what is left and a progress bar; related_to and finished lanes are folded below; the lists have their entries above the lanes', async (t) => {
  const world = model();
  world.lanes[1] = lane('L3', 'L1', 'depends_on', 7, 7, 0); // more left than the lane before it: the order is the server's, not by size
  const ui = await opened(t, { world });
  const body = ui.root.querySelector('.rv-lanebody');
  const buttons = body.querySelectorAll('button');
  assert.deepEqual(buttons.map((button) => button.dataset.lane || button.getAttribute('aria-controls')),
    ['L2-L1-depends_on', 'L3-L1-depends_on', 'rv-fold-related', 'L3-L2-related_to', 'rv-fold-done', 'L1-L0-depends_on']);
  const [first, second] = buttons;
  assert.equal(first.getAttribute('aria-current'), 'true', 'the lane a bare #review opens');
  assert.equal(second.getAttribute('aria-current'), 'false');
  assert.equal(first.querySelector('.rv-laneleft').textContent, S.review.left(3));
  assert.equal(first.querySelector('.rv-bar > i').style.getPropertyValue('width'), '67%', '(5 confirmed + 1 rejected) of 9');
  assert.equal(first.getAttribute('aria-label'), S.review.laneLabel('L2 Requirements', 'L1 Business', 'depends_on', 3, 67));
  assert.equal(first.getAttribute('title'), S.review.laneTitle(3, 5, 1));
  assert.equal(second.querySelector('.rv-bar > i').style.getPropertyValue('width'), '50%');

  const related = body.querySelector('#rv-fold-related');
  const done = body.querySelector('#rv-fold-done');
  assert.equal(related.hidden, true, 'folded until asked for');
  assert.equal(done.hidden, true);
  const [relatedFold, doneFold] = body.querySelectorAll('button.rv-fold');
  assert.equal(relatedFold.getAttribute('aria-expanded'), 'false');
  assert.match(relatedFold.textContent, new RegExp(S.review.related(1, 2).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  assert.match(doneFold.textContent, /1$/);
  await relatedFold.click();
  assert.equal(related.hidden, false);
  assert.equal(relatedFold.getAttribute('aria-expanded'), 'true');
  await relatedFold.click();
  assert.equal(related.hidden, true);

  // The queue, the batches, the deferred and the rejected Edges: one row above the lanes, each with its count.
  const column = ui.root.querySelector('.rv-lanes');
  const entries = column.querySelector('.rv-entries');
  assert.equal(column.childNodes[0], entries, 'above the heading and the lanes: never under the fold of 21 lanes');
  assert.equal(entries.getAttribute('role'), 'group');
  assert.equal(entries.getAttribute('aria-label'), S.review.lists);
  assert.deepEqual(entries.querySelectorAll('button.rv-entry').map((button) => [button.dataset.list, button.textContent, button.getAttribute('aria-current')]),
    [['queue', `${S.review.entries.queue} 6`, 'true'], ['batched', `${S.review.entries.batched} 0`, 'false'], ['deferred', `${S.review.entries.deferred} 0`, 'false'],
      ['rejected', `${S.review.entries.rejected} 1`, 'false']]);
  assert.equal(body.querySelector('button.rv-entry'), null, 'the lists are not among the lanes');
  assert.equal(ui.text('.rv-lanes > .colhead'), `${S.review.lanes} 6`);
});

test('a related_to lane that is the one shown has its fold open', async (t) => {
  const ui = await opened(t);
  ui.screen.pick({ kind: 'lane', pair: 'L3-L2', type: 'related_to' });
  await ui.server.flush();
  const fold = ui.root.querySelector('#rv-fold-related');
  assert.equal(fold.hidden, false);
  assert.equal(fold.querySelector('button.rv-lane').getAttribute('aria-current'), 'true');
  assert.deepEqual(ui.ids(), ['e_f6', 'e_e5']);
  assert.deepEqual(ui.root.querySelectorAll('button.rv-lane').filter((button) => button.getAttribute('aria-current') === 'true').length, 1);
});

// --- the list ---------------------------------------------------------------------------------------
test('the list shows the rows in the order and the groups the server gave: nothing is sorted on the page', async (t) => {
  const ui = await opened(t);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'neither by Edge id nor by gain');
  const hubs = ui.root.querySelectorAll('section.rv-hub');
  assert.deepEqual(hubs.map((hub) => hub.querySelectorAll('li.rv-row').map((row) => row.dataset.edge)), [['e_c3', 'e_a1'], ['e_b2']]);
  assert.match(hubs[0].querySelector('h4').textContent, /^L1BIZ-001Outbound flow/, 'the group head is the hub Node');
  assert.match(hubs[0].querySelector('h4').textContent, new RegExp(`${S.review.hubRows(2)}$`), 'with the rows of the group over all pages');
  assert.match(hubs[1].querySelector('h4').textContent, /^L1BIZ-002Return rules/);
  assert.equal(hubs[0].getAttribute('role'), 'group');
  assert.equal(hubs[0].getAttribute('aria-labelledby'), hubs[0].querySelector('h4').id);
  assert.notEqual(hubs[0].querySelector('h4').id, hubs[1].querySelector('h4').id);

  // another order from the server is another order on the page, with a hub heading two groups
  ui.world.queue = [ui.world.queue[1], ui.world.queue[2], ui.world.queue[0], ...ui.world.queue.slice(3)];
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_a1', 'e_b2', 'e_c3']);
  assert.deepEqual(ui.root.querySelectorAll('section.rv-hub').map((hub) => [hub.querySelector('h4 > .key').textContent, hub.querySelectorAll('li.rv-row').length]),
    [['BIZ-001', 1], ['BIZ-002', 1], ['BIZ-001', 1]]);
});

test('a row shows its from Node, the type and the key of the hub its arrow points at, the evidence summary, the impact flags and its own part of why it is where it is', async (t) => {
  const world = model();
  world.queue[0] = { ...world.queue[0], reason: 'x'.repeat(240), reasonTruncated: true };
  world.queue[1] = { ...world.queue[1], why: ['propagates', 'hub_gain', 'later_rule', 'gain'] }; // a newer server: a code this build has no words for
  world.queue[4] = { ...world.queue[4], why: ['related_last', 'gain'] }; // not this server's: `gain` for a row that has none, so no pill
  const ui = await opened(t, { world });
  const cut = ui.row('e_c3');
  const open = cut.querySelector('button.rv-open');
  // On screen: the from Node, the type, and an arrow that points at the hub by its key alone. The hub's
  // layer and title stand once in the head of the group; here the title is the tooltip.
  assert.deepEqual(open.children.map((child) => child.className), ['rv-node', 'rv-type', 'rv-to']);
  assert.equal(open.querySelector('.rv-node').textContent, 'PRD-001 Return intake');
  assert.equal(open.querySelector('.rv-type').textContent, 'depends_on');
  assert.equal(seen(open.querySelector('.rv-to')), '→ BIZ-001', 'the arrow ends at a key');
  assert.equal(open.querySelector('.rv-to .key').textContent, 'BIZ-001', 'in the style the key of the from Node has');
  assert.equal(open.querySelector('.rv-to .layer-dot'), null, 'the layer is not repeated on every row');
  assert.equal(open.querySelector('.rv-to').getAttribute('title'), 'Outbound flow');
  assert.equal(ui.row('e_b2').querySelector('.rv-to').getAttribute('title'), 'Return rules', 'each row its own hub');
  assert.equal(seen(ui.row('e_b2').querySelector('.rv-to')), '→ BIZ-002');
  assert.equal(cut.closest('section.rv-hub').querySelector('h4 .key').textContent, 'BIZ-001');
  assert.equal(cut.closest('section.rv-hub').querySelector('h4 .rv-hubtitle').textContent, 'Outbound flow');
  // For a screen reader the button names the whole pair, its parts apart from each other: the arrow is not read, the title is.
  assert.equal(spoken(open), 'PRD-001 Return intake depends_on BIZ-001 Outbound flow');
  assert.equal(cut.querySelector('.rv-reason').textContent, `${'x'.repeat(240)} …`, 'a cut reason says so');
  assert.equal(cut.querySelector('.rv-cut').getAttribute('title'), S.review.reasonCut);
  assert.equal(cut.querySelector('.rv-gain').textContent, S.review.gain(1));
  assert.equal(cut.querySelector('.rv-fills'), null);
  // Why it is where it is: the lane's reason by the list's head, the hub's in the hub's head, the row's own on the row.
  assert.equal(ui.text('.rv-listhead .rv-lanewhy'), `${S.review.whyFirst} ${S.review.why.propagates}`);
  const head = cut.closest('section.rv-hub').querySelector('h4');
  assert.equal(head.querySelector('.rv-hubwhy').textContent, S.review.why.hub_gain(5));
  assert.equal(head.querySelector('.rv-hubwhy').getAttribute('title'), S.review.hubWhyTitle);
  // The row's own part is its impact pill: the number is not written a second time beside it, and the
  // pill's tooltip says that it places the row.
  assert.equal(cut.querySelector('.rv-why'), null);
  assert.equal(cut.querySelector('.rv-meta').textContent, S.review.gain(1), 'the pill alone');
  assert.equal(cut.querySelector('.rv-gain').getAttribute('title'), S.review.gainTitle);
  assert.equal(ui.row('e_a1').querySelector('.rv-why').textContent, `${S.review.whyFirst} later_rule`, 'a code the page does not know stays on the row, as it is');
  assert.equal(ui.root.querySelectorAll('.rv-hubwhy').length, 2, 'once per hub, not per row');
  assert.equal(ui.root.querySelectorAll('.rv-lanewhy').length, 1, 'once per lane');

  const whole = ui.row('e_a1');
  assert.equal(whole.querySelector('.rv-reason').textContent, 'reason of e_a1');
  assert.equal(whole.querySelector('.rv-cut'), null);
  assert.equal(whole.querySelector('.rv-gain').textContent, 'impact +5');
  assert.equal(whole.querySelector('.rv-fills').textContent, S.review.fillsEmpty);
  assert.deepEqual(whole.querySelectorAll('.rv-decide button').map((button) => [button.textContent, button.getAttribute('aria-pressed')]),
    [[S.review.decision.confirm, 'false'], [S.review.decision.reject, 'false'], [S.review.decision.defer, 'false']]);
  assert.equal(whole.querySelector('.rv-decide').getAttribute('role'), 'group');
  assert.equal(whole.querySelector('.rv-decide').getAttribute('aria-label'), S.review.decideFor('PRD-002 → BIZ-001'));

  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  await ui.server.flush();
  const plain = ui.row('e_d4');
  assert.equal(plain.querySelector('.rv-gain'), null, 'no gain, no flag');
  assert.equal(plain.querySelector('.rv-why'), null, 'no gain of its own: the row repeats nothing its heads say');
  assert.equal(plain.closest('section.rv-hub').querySelector('.rv-hubwhy'), null, 'no gain at the hub either');
  assert.equal(ui.text('.rv-listhead .rv-lanewhy'), `${S.review.whyFirst} ${S.review.why.propagates}`, 'the lane\'s reason stands by the head');

  ui.screen.pick({ kind: 'lane', pair: 'L3-L2', type: 'related_to' });
  await ui.server.flush();
  assert.equal(ui.text('.rv-listhead .rv-lanewhy'), `${S.review.whyFirst} ${S.review.why.related_last}`);
  assert.deepEqual([ui.row('e_f6').querySelector('.rv-gain'), ui.row('e_f6').querySelector('.rv-why').textContent], [null, `${S.review.whyFirst} ${S.review.why.gain(0)}`],
    'the word gives way to the pill alone: on a row without one, a code that is sent is said');
  assert.equal(ui.row('e_e5').querySelector('.rv-why'), null);
});

test('a further Edge that runs the other way closes a cycle as the first does, and its decision shows on the row at once', async (t) => {
  const world = model();
  world.queue[0] = { ...world.queue[0], reverse: { id: 'e_aaa', type: 'depends_on', status: 'suggested', cycle: true },
    reverseOthers: [{ id: 'e_a1', type: 'constrained_by', status: 'suggested', cycle: true }, { id: 'e_far', type: 'implements', status: 'suggested', cycle: true }] };
  const ui = await opened(t, { world });
  const line = ui.row('e_c3').querySelector('.rv-reverse');
  await ui.toggle('e_c3', 'confirm').click();
  assert.equal(line.querySelector('.badge.err'), null, 'no counterpart is confirmed or drafted to be');
  await ui.toggle('e_a1', 'confirm').click(); // the second counterpart is a row of this page
  assert.equal(line.querySelector('.badge.err').textContent, S.review.cycleBoth);
  await ui.toggle('e_a1', 'reject').click();
  assert.equal(line.querySelector('.badge.err'), null, 'taken back at once');
  assert.match(line.textContent, new RegExp(S.review.cycleNote), 'the pair is still named as one that would');

  // In the evidence of the row, too: the third counterpart, an Edge of another page, is decided while it is open.
  ui.screen.select('e_c3', { now: true });
  await ui.rest();
  const shown = ui.root.querySelector('.rv-evidence .rv-reverse');
  assert.equal(shown.querySelector('.badge.err'), null);
  ui.screen.decide({ id: 'e_far', status: 'suggested', revision: 1 }, 'confirm');
  assert.equal(shown.querySelector('.badge.err').textContent, S.review.cycleBoth);
  assert.equal(line.querySelector('.badge.err').textContent, S.review.cycleBoth);
});

test('the reverse Edge stands directly under its row, with its status and the decision drafted on it', async (t) => {
  const world = model();
  world.queue[0] = { ...world.queue[0], reverse: { id: 'e_a1', type: 'depends_on', status: 'suggested', cycle: true },
    reverseOthers: [{ id: 'e_zz', type: 'related_to', status: 'confirmed', cycle: false }] };
  world.queue[2] = { ...world.queue[2], reverse: { id: 'e_conf', type: 'implements', status: 'confirmed', cycle: true } };
  const ui = await opened(t, { world });
  const li = ui.row('e_c3');
  const line = li.querySelector('.rv-reverse');
  assert.equal(line.parentElement, li, 'inside the row it belongs to');
  assert.equal(li.children[li.children.length - 1], line, 'under everything else of that row');
  assert.equal(li.parentElement.children[1], ui.row('e_a1'), 'and the next row follows it');
  assert.equal(ui.row('e_a1').querySelector('.rv-reverse'), null, 'a row without a reverse Edge has no such line');
  assert.equal(line.querySelector('.key').textContent, 'BIZ-001 → PRD-001', 'the counterpart runs the other way');
  assert.equal(line.querySelector('code').textContent, 'depends_on');
  assert.equal(line.querySelector('.st').textContent, 'suggested');
  assert.equal(line.querySelector('.rv-revdraft').textContent, S.review.reverseNoDraft);
  assert.match(line.textContent, new RegExp(S.review.reverseMore(1)));
  assert.match(line.textContent, new RegExp(S.review.cycleNote));

  await ui.toggle('e_a1', 'reject').click(); // the counterpart is a row of this page: its decision shows at once
  assert.equal(line.querySelector('.rv-revdraft').textContent, S.review.reverseDraft(S.review.decision.reject));
  await ui.toggle('e_a1', 'confirm').click();
  await ui.toggle('e_c3', 'confirm').click();
  assert.equal(line.querySelector('.rv-revdraft').textContent, S.review.reverseDraft(S.review.decision.confirm));
  assert.equal(line.querySelector('.badge.err').textContent, S.review.cycleBoth, 'both drafted "confirm": the pair would close a cycle');
  await ui.toggle('e_a1', 'defer').click();
  assert.equal(line.querySelector('.badge.err'), null);

  const confirmed = ui.row('e_b2').querySelector('.rv-reverse');
  assert.equal(confirmed.querySelector('.st').textContent, 'confirmed');
  assert.equal(confirmed.querySelector('code').textContent, 'implements');
  assert.equal(confirmed.querySelector('.badge.err'), null);
  await ui.toggle('e_b2', 'confirm').click();
  assert.equal(confirmed.querySelector('.badge.err').textContent, S.review.cycleBoth, 'the reverse is confirmed already');
});

test('a list of several lanes names each lane above its groups; one lane alone needs no such line', async (t) => {
  const ui = await opened(t);
  const why = `${S.review.whyFirst} ${S.review.why.propagates}`;
  assert.equal(ui.root.querySelectorAll('.rv-lanehead').length, 0);
  assert.equal(ui.text('.rv-listhead .rv-lanewhy'), why, 'one lane: its reason stands by the head of the list');
  ui.screen.pick({ kind: 'node', node: 'n_hub1' });
  await ui.server.flush();
  assert.deepEqual(ui.server.asked('/api/find').at(-1).params, { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, node: 'n_hub1' });
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_d4']);
  assert.deepEqual(ui.root.querySelectorAll('.rv-lanehead').map((head) => head.textContent), [`L2→L1depends_on2${why}`, `L3→L1depends_on1${why}`],
    'each lane says by its name why it is where it is');
  assert.equal(ui.root.querySelector('.rv-listhead .rv-lanewhy'), null, 'and the head of the list, which is of no one lane, does not');
  const list = ui.root.querySelector('.rv-list');
  assert.deepEqual(list.children.map((child) => child.className), ['rv-lanehead', 'rv-hub', 'rv-lanehead', 'rv-hub'], 'the same hub heads a group in each lane');
  assert.match(ui.text('.rv-listhead h3'), /BIZ-001 Outbound flow/, 'the head names the Node by its key and title once a row shows them');
  await ui.root.querySelector('.rv-listhead button').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review', 'back to the first lane of the queue');
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
});

test('a list longer than a page is turned 50 rows at a time, by the server', async (t) => {
  const world = model();
  world.queue = Array.from({ length: 120 }, (_, index) => edgeRow(`e_${String(index).padStart(3, '0')}`, REQ_A, index < 70 ? HUB1 : HUB2, { hubRows: index < 70 ? 70 : 50 }));
  world.lanes = [lane('L2', 'L1', 'depends_on', 120)];
  const ui = await opened(t, { world });
  const pager = ui.root.querySelector('.rv-pager');
  const [prev, next] = pager.querySelectorAll('button');
  assert.equal(ui.rows().length, 50);
  assert.equal(pager.hidden, false);
  assert.equal(ui.text('.rv-range'), S.review.range(1, 50, 120));
  assert.equal(pager.querySelector('.sub').textContent, S.review.pageOf(1, 3));
  assert.equal(prev.disabled, true);
  assert.equal(next.disabled, false);
  const counts = () => ui.root.querySelectorAll('section.rv-hub').map((hub) => [hub.querySelector('h4 .sub').textContent, hub.querySelectorAll('li.rv-row').length]);
  assert.deepEqual(counts(), [[S.review.hubRowsOf(50, 70), 50]], 'the hub has more rows than this page shows: the head counts both');
  await next.click();
  assert.equal(ui.rows().length, 0, 'the rows of the page before are not on screen while the next one is read');
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/find').at(-1).params.offset, 50);
  assert.deepEqual([ui.ids()[0], ui.ids().at(-1)], ['e_050', 'e_099']);
  assert.equal(ui.text('.rv-range'), S.review.range(51, 100, 120));
  assert.deepEqual(counts(), [[S.review.hubRowsOf(20, 70), 20], [S.review.hubRowsOf(30, 50), 30]], 'the rest of the first hub, the start of the second');
  assert.equal(prev.disabled, false);
  await next.click();
  await ui.server.flush();
  assert.equal(ui.rows().length, 20);
  assert.deepEqual(counts(), [[S.review.hubRowsOf(20, 50), 20]]);
  assert.equal(next.disabled, true);
  assert.equal(pager.querySelector('.sub').textContent, S.review.pageOf(3, 3));
  await prev.click();
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/find').at(-1).params.offset, 50);

  const short = await opened(t);
  assert.equal(short.root.querySelector('.rv-pager').hidden, true, 'one page: no pager');
  assert.deepEqual(short.root.querySelectorAll('section.rv-hub h4 .sub').map((count) => count.textContent), [S.review.hubRows(2), S.review.hubRows(1)],
    'a hub whose Edges are all listed under it has one number');
});

// 120 rows in one lane (three pages) beside the lanes of the small model.
function longWorld(rows = 120) {
  const world = model();
  const long = (count) => Array.from({ length: count }, (_, index) => edgeRow(`e_${String(index).padStart(3, '0')}`, REQ_A, HUB1, { hubRows: count }));
  world.resize = (count) => { world.queue = [...long(count), ...world.queue.filter((row) => row.lane !== 'L2-L1-depends_on')]; world.lanes[0] = lane('L2', 'L1', 'depends_on', count); };
  world.resize(rows);
  return world;
}

test('a page number belongs to its list: another lane, a lane that gave way and a Node that is gone all start at their first page', async (t) => {
  const ui = await opened(t, { world: longWorld() });
  const [, next] = ui.root.querySelectorAll('.rv-pager button');
  // every list request since `from`, as [pair or Node, offset]: a page beyond the end, read and then corrected, would show as two
  const asked = (from) => ui.server.asked('/api/find').slice(from).map((call) => [call.params.pair || call.params.node, call.params.offset]);
  await next.click();
  await ui.server.flush();
  assert.deepEqual(asked(1), [['L2-L1', 50]]);
  await ui.root.querySelectorAll('button.rv-lane')[1].click(); // from page 2 of the long lane to a lane of one row
  await ui.server.flush();
  assert.deepEqual(asked(2), [['L3-L1', 0]], 'asked for from its first page, once');
  assert.deepEqual(ui.ids(), ['e_d4']);
  assert.equal(ui.root.querySelector('.rv-pager').hidden, true);

  ui.screen.pick({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' });
  await ui.server.flush();
  await next.click();
  await ui.server.flush();
  assert.deepEqual(asked(3), [['L2-L1', 0], ['L2-L1', 50]]);
  ui.world.lanes = ui.world.lanes.filter((item) => item.id !== 'L2-L1-depends_on'); // the lane has no Edge any more: the address gives way to the first lane
  ui.world.queue = ui.world.queue.filter((row) => row.lane !== 'L2-L1-depends_on');
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review');
  assert.deepEqual(asked(5).at(-1), ['L3-L1', 0], 'the list that stands in is read from its first page');
  assert.equal(asked(5).some(([, offset]) => offset > 0 && offset !== 50), false);
  assert.deepEqual(asked(5).filter(([pair]) => pair === 'L3-L1'), [['L3-L1', 0]], 'once');
  assert.deepEqual(ui.ids(), ['e_d4']);

  const around = await opened(t, { world: longWorld(), hash: '#review/node/n_hub1' });
  around.screen.openRoute(['node', 'n_hub1']);
  await around.server.flush();
  await around.root.querySelectorAll('.rv-pager button')[1].click();
  await around.server.flush();
  assert.deepEqual([around.server.asked('/api/find').at(-1).params.node, around.server.asked('/api/find').at(-1).params.offset], ['n_hub1', 50]);
  around.world.queue = [edgeRow('e_b2', REQ_C, HUB2), ...around.world.queue.filter((row) => row.to.id !== 'n_hub1')]; // the Node left the model
  around.world.rejected = [];
  around.world.lanes[0] = lane('L2', 'L1', 'depends_on', 1);
  const before = around.server.asked('/api/find').length;
  around.screen.reload();
  await around.server.flush();
  assert.deepEqual(around.server.asked('/api/find').slice(before).map((call) => [call.params.node || call.params.pair, call.params.offset]),
    [['n_hub1', 50], ['L2-L1', 0]], 'the first lane from its first page, once');
  assert.deepEqual(around.ids(), ['e_b2']);
});

test('the pager stays while a page of its list is read: the keyboard stays on the button that was pressed, and a press meanwhile does nothing', async (t) => {
  const ui = await opened(t, { world: longWorld() });
  const pager = ui.root.querySelector('.rv-pager');
  const [prev, next] = pager.querySelectorAll('button');
  const body = ui.dom.document.body;
  const waits = () => [prev, next].map((button) => [button.getAttribute('aria-disabled'), button.getAttribute('aria-busy')]);
  const offsets = () => ui.server.asked('/api/find').map((call) => call.params.offset);
  assert.deepEqual(waits(), [[null, null], [null, null]]);
  next.focus();
  await next.click(); // Enter or Space on the focused button
  assert.equal(ui.rows().length, 0, 'the answer has not come: the rows of the page before are gone');
  assert.equal(pager.hidden, false, 'the pager is still there');
  assert.ok(focusOn(next), 'with the keyboard on the button that was pressed, however long the answer takes');
  assert.deepEqual(waits(), [['true', 'true'], ['true', 'true']], 'both buttons say that they wait');
  assert.deepEqual([prev.disabled, next.disabled], [true, false], 'and neither is switched off for it: a browser takes the keyboard from a button that is');
  await next.click();
  await next.click();
  await prev.click();
  assert.deepEqual(offsets(), [0, 50], 'a press while the page is read sends no request');
  await ui.server.flush();
  assert.deepEqual(offsets(), [0, 50], 'and is not made up for later');
  assert.equal(pager.querySelector('.sub').textContent, S.review.pageOf(2, 3));
  assert.deepEqual(waits(), [[null, null], [null, null]], 'page 2 is here: nothing waits');
  assert.ok(focusOn(next), 'the keyboard is still on the button that turned to it, so the next page is one more press');
  await next.click();
  await ui.server.flush();
  assert.equal(next.disabled, true);
  assert.ok(focusOn(prev), 'the last page: [Next 50] is off, its neighbour has the keyboard');
  await prev.click();
  await ui.server.flush();
  assert.ok(focusOn(prev));
  await prev.click();
  await ui.server.flush();
  assert.equal(prev.disabled, true);
  assert.ok(focusOn(next), 'the first page: the other way round');

  await next.click();
  const lane = ui.root.querySelector('button.rv-lane');
  lane.focus(); // the viewer went on to the lanes while the page was read
  await ui.server.flush();
  assert.ok(focusOn(lane), 'the focus is not pulled back from where the viewer went');

  const [failing] = (next.focus(), await next.click(), ui.server.waiting('/api/find'));
  assert.ok(focusOn(next));
  await ui.server.fail(failing, 'STORE_BUSY');
  assert.equal(pager.hidden, true, 'a list that failed has no pager');
  assert.deepEqual(waits(), [[null, null], [null, null]]);
  assert.ok(focusOn(ui.root.querySelector('.rv-list button.rv-retry')), 'the page did not come: the keyboard is on [Try again]');
  ui.dom.document.activeElement = body; // the viewer left the error box alone; later the page reads the model again
  ui.screen.reload();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  assert.equal(ui.server.waiting('/api/find').at(-1).params.offset, 100);
  assert.equal(pager.hidden, true, 'the page that failed is asked for again: its pager comes with it, not before it');
  await ui.server.flush();
  assert.equal(pager.hidden, false);
  assert.equal(ui.server.asked('/api/find').at(-1).params.offset, 100);
  assert.ok(focusOn(body), 'the page turn that failed is over: its button is not given the keyboard by a later list');

  await prev.click(); // a press that did not move the focus to the button (a pointer in a browser that leaves it where it was)
  await ui.server.flush();
  assert.ok(focusOn(body), 'nothing is focused that the viewer did not focus');

  prev.focus();
  await prev.click();
  assert.deepEqual([pager.hidden, focusOn(prev)], [false, true]);
  ui.screen.openRoute(['pair', 'L2-L1']); // back in the history while the page is read: another list, with a pager of its own
  assert.equal(pager.hidden, true, 'another list is read: the pager of the list before does not stand over it');
  assert.ok(focusOn(ui.screen.listBox), 'the pager went with the keyboard on it: the list has it, not the page body');
  assert.deepEqual(waits(), [[null, null], [null, null]]);
  await ui.server.flush();
  assert.equal(pager.hidden, false);
  assert.ok(focusOn(ui.screen.listBox), 'the pager of another list is not the one that was pressed');
  await next.click();
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/find').at(-1).params.offset, 50, 'and it turns its own pages');

  // The same holds from one list to another that also has a pager: a Node's Edges, then a lane's.
  const around = await opened(t, { world: longWorld(), hash: '#review/node/n_hub1' });
  around.screen.openRoute(['node', 'n_hub1']);
  await around.server.flush();
  const theirs = around.root.querySelector('.rv-pager');
  assert.equal(theirs.hidden, false);
  await theirs.querySelectorAll('button')[1].click();
  assert.equal(theirs.hidden, false);
  around.screen.pick({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' });
  assert.equal(theirs.hidden, true, 'a page turn that gave way to another list leaves no pager behind');
  await around.server.flush();
  assert.deepEqual([theirs.hidden, around.server.asked('/api/find').at(-1).params.offset], [false, 0]);
  await theirs.querySelectorAll('button')[1].click();
  assert.equal(around.server.asked('/api/find').at(-1).params.offset, 50, 'the pager of the new list is not left waiting by the turn before it');

  // And when there is no list to read at all (the lanes cannot be read, so the first one is not known).
  const lost = await opened(t, { world: longWorld() });
  const last = lost.root.querySelector('.rv-pager');
  assert.equal(last.hidden, false);
  lost.screen.reload();
  await settled();
  await lost.server.fail(lost.server.waiting('/api/review/summary')[0], 'STORE_BUSY');
  assert.equal(lost.rows().length, 0);
  assert.equal(last.hidden, true, 'no pager stands under a list that is not there');
});

test('a pager button that has the keyboard hands it on when the list read again leaves it off or leaves no pager', async (t) => {
  const ui = await opened(t, { world: longWorld() });
  const pager = ui.root.querySelector('.rv-pager');
  const [prev, next] = pager.querySelectorAll('button');
  await next.click();
  await ui.server.flush();
  next.focus();
  ui.world.resize(100); // page 2 is the last one now
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(next.disabled, true);
  assert.ok(focusOn(prev), 'the keyboard is on the neighbour, not on a button that is off');

  ui.world.resize(30); // one page is left
  await prev.click();
  await ui.server.flush();
  assert.equal(pager.hidden, true);
  assert.ok(focusOn(ui.root.querySelector('.rv-list')), 'no pager is left: the keyboard is in the list');
});

test('a list that got shorter than the page shown opens its last page that has rows, with one more request', async (t) => {
  const ui = await opened(t, { world: longWorld() });
  const pager = ui.root.querySelector('.rv-pager');
  const [prev, next] = pager.querySelectorAll('button');
  const offsets = (from = 0) => ui.server.asked('/api/find').slice(from).map((call) => call.params.offset);
  await next.click();
  await ui.server.flush();
  await next.click();
  await ui.server.flush();
  assert.deepEqual(offsets(), [0, 50, 100]);

  ui.world.resize(63); // 57 Edges of the lane were decided elsewhere
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(offsets(3), [100, 50], 'page 3 is empty now: page 2 is read instead');
  assert.equal(ui.rows().length, 13);
  assert.equal(ui.text('.rv-range'), S.review.range(51, 63, 63));
  assert.equal(pager.querySelector('.sub').textContent, S.review.pageOf(2, 2));
  assert.equal(ui.root.querySelector('.rv-list .empty'), null, 'not "no suggested Edge here" over a lane that has 63');
  assert.deepEqual([prev.disabled, next.disabled], [false, true]);

  ui.world.resize(120);
  ui.screen.reload();
  await ui.server.flush();
  await next.click(); // the list shrank since the page was drawn, and the viewer asks for the page after it
  ui.world.resize(40);
  await ui.server.flush();
  assert.deepEqual(offsets(5), [50, 100, 0]);
  assert.equal(ui.rows().length, 40);
  assert.equal(pager.hidden, true, 'one page is left');

  // Once: a list that shrinks again while its last page is read is shown as it comes, with the pager to go back by.
  ui.world.resize(120);
  ui.screen.reload();
  await ui.server.flush();
  await next.click();
  await ui.server.flush();
  await next.click();
  await ui.server.flush();
  const before = ui.server.asked('/api/find').length;
  ui.world.resize(60);
  ui.screen.reload();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  await ui.server.answer(ui.server.waiting('/api/find')[0]); // offset 100 of 60: empty
  ui.world.resize(30);
  await ui.server.flush(); // offset 50 of 30: empty again
  assert.deepEqual(offsets(before), [100, 50], 'no third request by itself');
  assert.equal(ui.text('.rv-list .empty'), S.review.empty.queue);
  assert.equal(pager.hidden, false, 'the pager stays on a later page of a list that fits one page now');
  assert.equal(prev.disabled, false);
  await prev.click();
  await ui.server.flush();
  assert.equal(ui.rows().length, 30);
  ui.world.resize(120); // and the rule holds again for the next list that shrinks
  ui.screen.reload();
  await ui.server.flush();
  await next.click();
  await ui.server.flush();
  ui.world.resize(20);
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.rows().length, 20);
});

test('on a server started with --read-only the deferred list says that no defer is recorded here; the rejected list offers only "reopen"', async (t) => {
  const ui = await opened(t, { project: { ...PROJECT, edit: false } });
  const [queue, , deferred, rejected] = ui.root.querySelectorAll('button.rv-entry');
  await deferred.click();
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/find').at(-1).params.view, 'deferred');
  assert.equal(ui.nav.hash, '#review/view/deferred');
  assert.equal(ui.text('.rv-list'), S.review.empty.deferred + S.review.deferredNoteOff);
  assert.match(S.review.deferredNoteOff, /--read-only.*inspan gui.*--read-only/);
  assert.match(KO.review.deferredNoteOff, /--read-only.*inspan gui.*--read-only/);
  assert.equal(deferred.getAttribute('aria-current'), 'true');
  assert.equal(queue.getAttribute('aria-current'), 'false');
  assert.equal(ui.root.querySelectorAll('button.rv-lane').filter((button) => button.getAttribute('aria-current') === 'true').length, 0, 'no lane is the one shown');

  await rejected.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/rejected');
  assert.deepEqual(ui.server.asked('/api/find').at(-1).params, { kind: 'suggested_edges', view: 'rejected', limit: 50, offset: 0 });
  assert.deepEqual(ui.ids(), ['e_r1']);
  assert.deepEqual(ui.row('e_r1').querySelectorAll('.rv-decide button').map((button) => button.textContent), [S.review.decision.reopen]);
  await ui.toggle('e_r1', 'reopen').click();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_r1', decision: 'reopen', revision: 1, note: '' }]);
  assert.deepEqual(ui.pressed('e_r1'), ['reopen']);
  assert.match(ui.text('.rv-counts'), new RegExp(`${S.review.decision.reopen} 1`));
  for (const key of ['c', 'r', 'd']) await ui.root.querySelector('.rv-list').fire('keydown', { key, target: ui.row('e_r1').querySelector('button.rv-open') });
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_r1', decision: 'reopen', revision: 1, note: '' }], 'a key decides nothing the row has no button for');
  await queue.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review', 'the queue is #review itself');
  assert.equal(queue.getAttribute('aria-current'), 'true');
  assert.deepEqual(ui.server.posts(), [], 'nothing was written');
});

// --- decisions and the draft -------------------------------------------------------------------------
test('a toggle writes the decision to the draft, a second press takes it back, and the draft survives a re-render and a new page', async (t) => {
  const ui = await opened(t);
  await ui.toggle('e_a1', 'confirm').click();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }], 'Edge id, decision, the revision seen, the note');
  assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
  assert.equal(ui.row('e_a1').dataset.decision, 'confirm');
  assert.deepEqual(ui.pressed('e_c3'), []);
  assert.equal(ui.screen.selected, 'e_a1', 'the row decided is the selected one');

  await ui.toggle('e_a1', 'reject').click(); // three-way: one decision at a time
  assert.deepEqual(ui.pressed('e_a1'), ['reject']);
  assert.deepEqual(stored(ui.storage).map((entry) => entry.decision), ['reject']);
  await ui.toggle('e_c3', 'defer').click();
  assert.deepEqual(stored(ui.storage).map((entry) => [entry.edgeId, entry.decision]), [['e_a1', 'reject'], ['e_c3', 'defer']]);

  const before = ui.row('e_a1');
  ui.screen.reload(); // the page read the model again: every row is drawn anew
  await ui.server.flush();
  assert.notEqual(ui.row('e_a1'), before);
  assert.deepEqual([ui.pressed('e_a1'), ui.pressed('e_c3'), ui.pressed('e_b2')], [['reject'], ['defer'], []]);
  assert.equal(ui.row('e_a1').querySelector('.rv-check'), null, 'nothing changed: nothing to check again');

  const later = await opened(t, { storage: ui.storage }); // the page was loaded again
  assert.deepEqual([later.pressed('e_a1'), later.pressed('e_c3')], [['reject'], ['defer']]);
  assert.match(later.text('.rv-counts'), /Reject 1.*Defer 1/);

  await later.toggle('e_a1', 'reject').click(); // pressed again: taken back
  assert.deepEqual(later.pressed('e_a1'), []);
  assert.equal(later.row('e_a1').dataset.decision, '');
  await later.toggle('e_c3', 'defer').click();
  assert.equal(later.storage.data.has(KEY), false, 'the last decision taken back leaves no draft');
});

test('after the model is read again a draft whose Edge has another revision keeps its place and is marked "check again"', async (t) => {
  const ui = await opened(t);
  await ui.toggle('e_a1', 'confirm').click();
  await ui.toggle('e_c3', 'reject').click();
  assert.equal(ui.root.querySelector('.rv-check'), null);
  ui.world.queue[1] = { ...ui.world.queue[1], revision: 2, reason: 'reason written again' };
  ui.screen.reload();
  await ui.server.flush();
  const mark = ui.row('e_a1').querySelector('.rv-check');
  assert.equal(mark.textContent, S.review.checkAgain);
  assert.equal(mark.getAttribute('title'), S.review.checkAgainTitle);
  assert.equal(ui.row('e_c3').querySelector('.rv-check'), null, 'only the Edge that changed');
  assert.deepEqual(ui.pressed('e_a1'), ['confirm'], 'the decision is kept');
  assert.deepEqual(stored(ui.storage)[0], { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }, 'still the revision the viewer saw');
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1));
  assert.match(ui.text('.rv-counts'), /Confirm 1.*Reject 1/, 'it still counts');

  await ui.toggle('e_a1', 'confirm').click(); // read again and kept: the press does not take it back
  assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
  assert.equal(stored(ui.storage)[0].revision, 2, 'now for the revision on screen');
  assert.equal(ui.row('e_a1').querySelector('.rv-check'), null);
  assert.equal(ui.root.querySelector('.rv-tocheck'), null);
  await ui.toggle('e_a1', 'confirm').click();
  assert.deepEqual(ui.pressed('e_a1'), [], 'and the next press does');
});

test('each reading of the model judges the draft anew: a mark does not outlive the change that caused it', async (t) => {
  const ui = await opened(t, { storage: memory(draftOf(['e_a1', 'confirm', 1], ['e_d4', 'reject', 1])) });
  assert.equal(ui.server.asked('/api/review/edges/e_d4').length, 1, 'e_d4 is in another lane: read by itself');
  ui.world.queue[1] = { ...ui.world.queue[1], revision: 3 };
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1));
  assert.equal(ui.server.asked('/api/review/edges/e_d4').length, 2, 'and read again with the model');

  ui.world.queue[1] = { ...ui.world.queue[1], revision: 1 }; // the change was undone (a backup restored)
  ui.world.missing.add('e_d4');
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.row('e_a1').querySelector('.rv-check'), null, 'as the viewer saw it: nothing to check');
  assert.equal(ui.root.querySelector('.rv-tocheck'), null);
  assert.deepEqual(ui.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent), ['e_d4'], 'what was fine a reading ago is gone now');
});

test('choosing another decision on a row marked "check again" is a decision for the revision on screen', async (t) => {
  const ui = await opened(t, { storage: memory(draftOf(['e_a1', 'confirm', 1, 'kept note'])) });
  ui.world.queue[1] = { ...ui.world.queue[1], revision: 3 };
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.row('e_a1').querySelector('.rv-check').textContent, S.review.checkAgain);
  await ui.toggle('e_a1', 'reject').click();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'reject', revision: 3, note: 'kept note' }], 'the note stays with the Edge');
  assert.equal(ui.row('e_a1').querySelector('.rv-check'), null);
});

test('drafted Edges the page does not show are read one by one: changed ones are counted, those that left the queue are listed until removed', async (t) => {
  const world = model();
  world.others = [edgeRow('e_x9', FLOW_E, HUB2, { status: 'confirmed', revision: 2 })]; // confirmed elsewhere since
  world.queue[3] = { ...world.queue[3], revision: 4 }; // e_d4, in another lane than the one shown
  world.missing.add('e_y8'); // deleted since
  const storage = memory(draftOf(['e_c3', 'confirm'], ['e_d4', 'reject', 1], ['e_x9', 'confirm', 1, 'was sure'], ['e_y8', 'defer'], ['e_f6', 'defer']));
  const ui = await opened(t, { world, storage });
  assert.deepEqual(ui.server.asked('/api/review/edges/').map((call) => call.path),
    ['/api/review/edges/e_d4', '/api/review/edges/e_x9', '/api/review/edges/e_y8', '/api/review/edges/e_f6'], 'not e_c3: its row is on the page');
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1), 'e_d4 has another revision');
  const gone = ui.root.querySelector('.rv-gone');
  assert.equal(gone.hidden, false);
  assert.equal(gone.querySelector('strong').textContent, S.review.gone(2));
  assert.deepEqual(gone.querySelectorAll('li').map((item) => item.querySelector('code').textContent), ['e_x9', 'e_y8']);
  assert.match(gone.querySelectorAll('li')[0].textContent, /Confirm · was sure/, 'with the decision and the note it had');
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 1', 'Defer 1'], 'the two that left are not counted');
  assert.equal(stored(ui.storage).length, 5, 'nothing is dropped by itself');
  assert.equal(ui.text('.rv-notice'), S.review.draftNotice(3, '8871'), 'the notice speaks of the decisions the counts show: the two that left are listed apart');

  await gone.querySelectorAll('li')[0].querySelector('button').click();
  assert.deepEqual(stored(ui.storage).map((entry) => entry.edgeId), ['e_c3', 'e_d4', 'e_y8', 'e_f6']);
  assert.equal(gone.querySelector('strong').textContent, S.review.gone(1));
  await gone.querySelector('li button').click();
  assert.equal(gone.hidden, true);

  const asked = ui.server.calls.length;
  ui.screen.show(); // shown again without a new reading: nothing is asked twice
  await ui.server.flush();
  assert.equal(ui.server.calls.length, asked);
});

test('a drafted Edge whose check fails for a passing reason is neither gone nor changed, and is asked again at the next reading', async (t) => {
  const ui = mount(t, { storage: memory(draftOf(['e_d4', 'confirm'])) });
  ui.screen.show();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  await ui.server.answer(ui.server.waiting('/api/find')[0]);
  await ui.server.fail(ui.server.waiting('/api/review/edges/e_d4')[0], 'STORE_BUSY');
  assert.equal(ui.root.querySelector('.rv-gone').hidden, true);
  assert.equal(ui.root.querySelector('.rv-tocheck'), null);
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 0', 'Defer 0']);
  assert.equal(ui.server.waiting().length, 0, 'not asked in a loop');
  ui.world.missing.add('e_d4');
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-gone').hidden, false);
});

test('the check of drafted Edges is one pass at a time and a few requests at a time, waits while the tab is away, and an answer of the reading before marks nothing', async (t) => {
  const world = model();
  world.queue[3] = { ...world.queue[3], revision: 4 }; // e_d4 changed since it was decided on
  world.queue.push(...['e_g1', 'e_g2', 'e_g3'].map((id) => edgeRow(id, FLOW_E, HUB2)));
  // Six drafted Edges the first page does not show: two more than are asked about at a time. The decision of a batch comes first.
  const ui = mount(t, { world, storage: memory(draftOf(['e_f6', 'defer', 1], ['e_e5', 'defer'], ['e_g1', 'defer'], ['e_g2', 'defer'], ['e_g3', 'defer'], ['e_d4', 'reject', 1])) });
  const checks = () => ui.server.asked('/api/review/edges/').map((call) => call.path.split('/').pop());
  const read = async () => { // one reading of the model up to its first checks, which wait
    await settled();
    await ui.server.answer(ui.server.waiting('/api/review/summary').at(-1));
    await ui.server.answer(ui.server.waiting('/api/find').at(-1));
    return ui.server.waiting('/api/review/edges/');
  };
  const four = ['e_d4', 'e_f6', 'e_e5', 'e_g1'];
  ui.screen.show();
  const first = await read();
  assert.equal(CHECK_AT_ONCE, 4);
  assert.deepEqual(checks(), four, 'as many as are asked about at a time, and no more');
  ui.screen.show(); // shown again meanwhile: the pass under way is the only one
  await settled();
  assert.deepEqual(checks(), four);
  assert.equal(ui.root.querySelector('.rv-tocheck'), null, 'nothing is drawn before the pass is over');

  await ui.server.answer(first[0]); // one answer is here: the next Edge is asked about
  assert.deepEqual(checks(), [...four, 'e_g2']);
  assert.equal(ui.root.querySelector('.rv-tocheck'), null, 'the tray is drawn once for the pass, not once for each answer');
  ui.page.open = false; // the viewer left: the answers on their way are taken, no further one is asked for
  for (const call of ui.server.waiting('/api/review/edges/')) await ui.server.answer(call);
  assert.deepEqual(checks(), [...four, 'e_g2']);
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1), 'the pass ended there: what it learned is drawn');
  ui.page.open = true;
  ui.screen.show();
  await settled();
  assert.deepEqual(checks(), [...four, 'e_g2', 'e_g3'], 'the rest when the tab is back');
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1));

  const [late] = ui.server.waiting('/api/review/edges/e_g3'); // on its way when the model is read again
  const stale = ui.server.said(late);
  stale.result.edge.revision = 9;
  ui.screen.reload();
  await ui.server.flush(late);
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1), 'this reading: e_d4 changed, e_g3 is as it was');
  late.done = true;
  late.resolve(stale);
  await settled();
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1), 'what the reading before said of e_g3 marks nothing');

  ui.screen.reload();
  const [failing] = await read(); // the check of e_d4, of this reading
  assert.equal(failing.path, '/api/review/edges/e_d4');
  ui.screen.reload();
  await ui.server.flush(failing);
  await ui.server.fail(failing, 'NOT_FOUND');
  assert.equal(ui.root.querySelector('.rv-gone').hidden, true, 'nor does its failure take an Edge out of the queue');
  assert.equal(ui.text('.rv-tocheck'), S.review.toCheck(1));
});

test('the tray counts the decisions by kind and says when they are more than one batch holds; a defer is not counted against it', async (t) => {
  const world = model();
  world.batchMax = 2;
  const ui = await opened(t, { world });
  assert.equal(ui.text('.rv-counts'), S.review.draftNone);
  assert.equal(ui.root.querySelector('.rv-notice').hidden, true, 'no draft: no notice');
  assert.deepEqual(shownButtons(ui.root.querySelector('.rv-clear')), [], 'and nothing to clear');
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_a1', 'reject').click();
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => [count.dataset.kind, count.textContent]),
    [['confirm', 'Confirm 1'], ['reject', 'Reject 1'], ['defer', 'Defer 0']]);
  const limit = ui.root.querySelector('.rv-limit');
  assert.equal(limit.hidden, true, 'two decisions fit a batch of two');
  await ui.toggle('e_b2', 'defer').click();
  assert.match(ui.text('.rv-counts'), /Defer 1/);
  assert.equal(limit.hidden, true, 'the defer is no decision of the batch');
  await ui.toggle('e_b2', 'confirm').click();
  assert.equal(limit.hidden, false);
  assert.equal(limit.textContent, S.review.overLimit(3, 2));
  await ui.toggle('e_b2', 'confirm').click();
  assert.equal(limit.hidden, true);
  assert.equal(limit.textContent, '');
});

test('while decisions wait, the tab says that they live in this browser at this address and that --port must stay the same', async (t) => {
  const ui = await opened(t);
  const notice = ui.root.querySelector('.rv-notice');
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(notice.hidden, false);
  assert.equal(notice.textContent, S.review.draftNotice(1, '8871'));
  assert.match(notice.textContent, /--port \(8871\)/);
  assert.match(KO.review.draftNotice(2, '8871'), /보내지 않은 결정 2개는 이 주소의 브라우저에만 있습니다.*--port를 같은 값\(8871\)으로/);
  assert.equal(notice.classList.contains('unsaved'), false);
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(notice.hidden, true);
  assert.equal(notice.textContent, '');
});

test('[Prepare batch] is there but off, with the reason of this server beside it', async (t) => {
  const ui = await opened(t);
  const button = ui.root.querySelector('button.rv-prepare');
  assert.equal(button.textContent, S.review.prepare);
  assert.equal(button.disabled, true);
  assert.equal(ui.text('.rv-preparewhy'), S.review.prepareUnavailable, '/api/project does not say gui.edit');
  assert.equal(button.getAttribute('aria-describedby'), ui.root.querySelector('.rv-preparewhy').id, 'the reason is read with the button');
  await ui.toggle('e_c3', 'confirm').click();
  assert.equal(button.disabled, true, 'decisions do not switch it on in this stage');

  const off = await opened(t, { project: { projectRoot: '/work/app', edit: false } });
  assert.equal(off.root.querySelector('button.rv-prepare').disabled, true);
  assert.equal(off.text('.rv-preparewhy'), S.review.prepareEditOff);
});

test('the summary says when no batch could be prepared on this model, and why', async (t) => {
  const world = model();
  world.summaryExtra = { canPrepare: false, validation: 'passed', prepareBlocked: { reason: 'confirmed_cycle', nodeIds: ['n_a', 'n_b', 'n_a'], edgeIds: ['e_1', 'e_2'] } };
  const ui = await opened(t, { world });
  const box = ui.root.querySelector('.rv-blocked');
  assert.equal(box.hidden, false);
  assert.equal(box.textContent, `${S.review.blocked.title} ${S.review.blocked.confirmed_cycle} n_a → n_b → n_a · ${S.review.refused.cycleEdges} e_1 e_2`, 'an answer without keys: by the IDs');
  ui.world.summaryExtra = { canPrepare: false, validation: 'passed', prepareBlocked: { reason: 'confirmed_cycle', nodeIds: ['n_a', 'n_b', 'n_a'], nodeKeys: ['BIZ-001', 'PRD-002', 'BIZ-001'], edgeIds: ['e_1', 'e_2'] } };
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(box.textContent, `${S.review.blocked.title} ${S.review.blocked.confirmed_cycle} BIZ-001 → PRD-002 → BIZ-001 · ${S.review.refused.cycleEdges} e_1 e_2`, 'the Nodes by their keys, in the order of the way');
  assert.deepEqual(box.querySelectorAll('.rv-cycleids .key').map((key) => key.textContent), ['BIZ-001', 'PRD-002', 'BIZ-001']);
  ui.world.summaryExtra = { canPrepare: false, validation: 'failed', prepareBlocked: { reason: 'invalid_model', errors: 3 } };
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(box.textContent, `${S.review.blocked.title} ${S.review.blocked.invalid_model(3)}`);
  ui.world.summaryExtra = {};
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(box.hidden, true);
  assert.equal(box.textContent, '');
});

test('a browser that refuses storage: the screen works, the decisions live in the page, and the tray says so', async (t) => {
  for (const storage of [{ getItem: refuses, setItem: refuses, removeItem: refuses }, null]) {
    const ui = await opened(t, { storage });
    assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
    await ui.toggle('e_a1', 'confirm').click();
    await ui.toggle('e_c3', 'defer').click();
    assert.deepEqual([ui.pressed('e_a1'), ui.pressed('e_c3')], [['confirm'], ['defer']]);
    assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 0', 'Defer 1']);
    const notice = ui.root.querySelector('.rv-notice');
    assert.equal(notice.textContent, S.review.draftUnsaved(2), 'not the promise that the same --port brings them back');
    assert.equal(notice.classList.contains('unsaved'), true);
    ui.screen.reload();
    await ui.server.flush();
    assert.deepEqual(ui.pressed('e_a1'), ['confirm'], 'still there after the model is read again');
    await ui.toggle('e_a1', 'confirm').click();
    await ui.toggle('e_c3', 'defer').click();
    assert.equal(notice.hidden, true);
  }
});

test('a write the browser refuses later is told at once, and a later one that works takes the warning back', async (t) => {
  const storage = memory();
  const ui = await opened(t, { storage });
  await ui.toggle('e_a1', 'confirm').click();
  const notice = ui.root.querySelector('.rv-notice');
  assert.equal(notice.classList.contains('unsaved'), false);
  const write = storage.setItem;
  storage.setItem = refuses; // the quota is full
  await ui.toggle('e_c3', 'reject').click();
  assert.equal(notice.textContent, S.review.draftUnsaved(2));
  storage.setItem = write;
  await ui.toggle('e_b2', 'defer').click();
  assert.equal(notice.textContent, S.review.draftNotice(3, '8871'));
  assert.equal(stored(storage).length, 3, 'the whole draft is written each time');
});

test('"clear draft" asks once more, then drops every decision and what was stored', async (t) => {
  const ui = await opened(t, { storage: memory(draftOf(['e_a1', 'confirm'], ['e_d4', 'defer'])) });
  const box = ui.root.querySelector('.rv-clear');
  await box.querySelector('button.rv-clearbtn').click();
  assert.equal(box.querySelector('.rv-clearask').textContent, S.review.clearAsk(2));
  assert.equal(focused(), box.querySelector('button.rv-clearno'), 'the keyboard lands on the answer that changes nothing');
  assert.equal(stored(ui.storage).length, 2, 'nothing is dropped by the first press');
  await box.querySelector('button.rv-clearno').click();
  assert.equal(stored(ui.storage).length, 2);
  assert.equal(focused(), box.querySelector('button.rv-clearbtn'));
  await box.querySelector('button.rv-clearbtn').click();
  await box.querySelector('button.rv-clearyes').click();
  assert.equal(ui.storage.data.has(KEY), false);
  assert.deepEqual(ui.pressed('e_a1'), []);
  assert.equal(ui.text('.rv-counts'), S.review.draftNone);
  assert.deepEqual([shownButtons(box), box.querySelector('.rv-clearask').hidden, box.querySelector('.rv-clearask').textContent], [[], true, ''], 'nothing left to clear');
  assert.equal(focused(), ui.row(ui.screen.selected).querySelector('button.rv-open'), 'the button pressed is gone: the keyboard goes to the selected row');
});

test('the note belongs to the selected row\'s decision: off without one, 490 characters at most, kept with the Edge', async (t) => {
  const ui = await opened(t);
  const field = ui.root.querySelector('#rv-note');
  assert.equal(field.getAttribute('maxlength'), null, 'the browser would count UTF-16 units: the page cuts by characters itself');
  assert.equal(ui.screen.selected, 'e_c3', 'the first row is selected when a page is drawn');
  assert.equal(field.disabled, true, 'no decision, no note');
  assert.equal(field.getAttribute('placeholder'), S.review.noteHint);
  assert.equal(ui.text('.rv-notehead label'), S.review.noteFor('PRD-001 → BIZ-001'));
  assert.equal(ui.root.querySelector('.rv-notehead label').getAttribute('for'), 'rv-note');
  field.value = 'typed into a field that is off';
  await field.fire('input');
  assert.equal(ui.storage.data.has(KEY), false);

  await ui.toggle('e_c3', 'reject').click();
  assert.equal(field.disabled, false);
  assert.equal(field.value, '');
  field.value = '가'.repeat(600);
  await field.fire('input');
  assert.equal(Array.from(field.value).length, 490, 'cut in the field too');
  assert.equal(Array.from(stored(ui.storage)[0].note).length, 490);
  assert.equal(ui.text('.rv-notecount'), S.review.noteCount(490, 490));
  // Characters outside the basic plane are two UTF-16 units each and one character of the limit.
  field.value = '😀'.repeat(300);
  await field.fire('input');
  assert.equal(field.value, '😀'.repeat(300), '300 characters (600 units) fit');
  assert.equal(ui.text('.rv-notecount'), S.review.noteCount(300, 490));
  field.value = `${'😀'.repeat(489)}ab`;
  await field.fire('input');
  assert.equal(field.value, `${'😀'.repeat(489)}a`, 'cut after the 490th character, not in the middle of one');
  assert.equal(stored(ui.storage)[0].note, field.value);
  field.value = 'the spec says otherwise';
  await field.fire('input');
  assert.equal(stored(ui.storage)[0].note, 'the spec says otherwise');

  await ui.row('e_a1').querySelector('button.rv-open').click(); // another row: its own note
  assert.equal(field.disabled, true);
  assert.equal(field.value, '');
  assert.equal(ui.text('.rv-notehead label'), S.review.noteFor('PRD-002 → BIZ-001'));
  await ui.toggle('e_a1', 'confirm').click();
  field.value = 'second note';
  await field.fire('input');
  assert.deepEqual(stored(ui.storage).map((entry) => entry.note), ['the spec says otherwise', 'second note'], 'one note per decision, none for the batch');

  await ui.row('e_c3').querySelector('button.rv-open').click();
  assert.equal(field.value, 'the spec says otherwise');
  await ui.toggle('e_c3', 'confirm').click(); // another decision on the same Edge keeps the note
  assert.equal(stored(ui.storage)[0].note, 'the spec says otherwise');
  await ui.toggle('e_c3', 'confirm').click(); // taken back: no decision, so no note is shown or stored
  assert.equal(field.disabled, true);
  assert.equal(field.value, '');
  assert.deepEqual(stored(ui.storage).map((entry) => entry.edgeId), ['e_a1']);
  assert.doesNotMatch(ui.storage.data.get(KEY), /the spec says otherwise/, 'a note without a decision is not stored');
});

test('the note of a decision taken back comes back when the Edge is decided again, while the page lives', async (t) => {
  const ui = await opened(t);
  const field = ui.root.querySelector('#rv-note');
  const type = async (text) => { field.value = text; await field.fire('input'); };
  await ui.toggle('e_c3', 'reject').click();
  await type('direction is wrong; the type should be constrained_by');
  // One stray R in the list (or the pressed button pressed again) takes the decision back.
  await ui.root.querySelector('.rv-list').fire('keydown', { key: 'r', target: ui.row('e_c3').querySelector('button.rv-open') });
  assert.deepEqual([ui.pressed('e_c3'), field.value, stored(ui.storage)], [[], '', []]);
  await ui.toggle('e_c3', 'reject').click();
  assert.equal(field.value, 'direction is wrong; the type should be constrained_by', 'the note is back with the decision');
  assert.equal(stored(ui.storage)[0].note, 'direction is wrong; the type should be constrained_by', 'and stored with it');
  await ui.toggle('e_c3', 'reject').click();
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(field.value, 'direction is wrong; the type should be constrained_by', 'with whichever decision comes next');
  await type('');
  await ui.toggle('e_c3', 'defer').click();
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(field.value, '', 'a note the viewer emptied does not come back');

  // Another Edge has its own; a note is kept only for a decision the viewer took back by its toggle.
  await type('second thoughts');
  await ui.row('e_a1').querySelector('button.rv-open').click();
  await ui.toggle('e_a1', 'confirm').click();
  assert.equal(field.value, '');
  await ui.row('e_c3').querySelector('button.rv-open').click();
  await ui.toggle('e_c3', 'defer').click(); // taken back with its note "second thoughts"
  await ui.root.querySelector('.rv-clearbtn').click();
  await ui.root.querySelector('.rv-clearyes').click(); // everything dropped on purpose
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(field.value, '', '[Clear draft] drops the kept notes too');

  // The page of another project (the same address, started for another folder) has none of them.
  await type('kept for this project');
  await ui.toggle('e_c3', 'defer').click();
  ui.page.project = { ...ui.page.project, projectRoot: '/work/other' };
  ui.screen.show();
  await ui.toggle('e_c3', 'defer').click();
  assert.equal(field.value, '');
});

test('two windows of one project show the same draft: a decision taken in one is taken over by the other, and none is overwritten', async (t) => {
  const browser = browserData();
  const a = await opened(t, { storage: browser.open() });
  const b = await opened(t, { storage: browser.open() });
  const kinds = () => stored(a.storage).map((entry) => [entry.edgeId, entry.decision]);
  await a.toggle('e_a1', 'confirm').click();
  await a.toggle('e_c3', 'reject').click();
  assert.deepEqual([b.pressed('e_a1'), b.pressed('e_c3')], [['confirm'], ['reject']], 'the other window shows them at once');
  assert.equal(b.row('e_a1').dataset.decision, 'confirm');
  assert.deepEqual(b.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 1', 'Defer 0']);
  assert.equal(b.text('.rv-notice'), S.review.draftNotice(2, '8871'));

  await b.toggle('e_b2', 'defer').click();
  assert.deepEqual(kinds(), [['e_a1', 'confirm'], ['e_c3', 'reject'], ['e_b2', 'defer']], 'the second window wrote its decision beside the first one\'s, not over them');
  assert.deepEqual([a.pressed('e_a1'), a.pressed('e_c3'), a.pressed('e_b2')], [['confirm'], ['reject'], ['defer']]);
  assert.equal(a.text('.rv-notice'), S.review.draftNotice(3, '8871'), 'and what the first window says is true');

  await b.toggle('e_a1', 'confirm').click(); // taken back in one window
  assert.deepEqual(a.pressed('e_a1'), []);
  b.root.querySelector('#rv-note').value = 'the type is wrong'; // e_a1 was the selected row of b; select the rejected one
  await b.row('e_c3').querySelector('button.rv-open').click();
  b.root.querySelector('#rv-note').value = 'the type is wrong';
  await b.root.querySelector('#rv-note').fire('input');
  await a.row('e_c3').querySelector('button.rv-open').click();
  assert.equal(a.root.querySelector('#rv-note').value, 'the type is wrong', 'a note travels the same way');

  const calls = b.server.calls.length;
  browser.data.set(KEY, JSON.stringify({ version: 1, entries: [{ edgeId: 'e_b2', decision: 'confirm', revision: 1, note: '' }] }));
  a.storage.setItem('inspan:lang', 'ko'); // another key of the same storage is not the draft
  assert.deepEqual(b.pressed('e_b2'), ['defer']);
  for (const heard of b.storage.listeners) heard({ key: KEY, newValue: browser.data.get(KEY), storageArea: {} }); // nor is the same key of another storage
  assert.deepEqual(b.pressed('e_b2'), ['defer']);
  for (const heard of b.storage.listeners) heard({ key: null, newValue: null, storageArea: b.storage }); // the storage was emptied or replaced as a whole
  assert.deepEqual([b.pressed('e_b2'), b.pressed('e_c3')], [['confirm'], []], 'what is stored now');
  assert.deepEqual(b.server.calls.slice(calls).map((call) => [call.method, call.path]), [['GET', '/api/review/summary'], ['GET', '/api/find']],
    'Edges of the page are compared with what the page knows: none is asked about. A decision left the draft, so the numbers and the list on screen are read once each');

  await a.root.querySelector('button.rv-clearbtn').click();
  await a.root.querySelector('button.rv-clearyes').click();
  assert.deepEqual(b.pressed('e_b2'), [], 'cleared in one window, cleared in the other');
  assert.equal(b.root.querySelector('.rv-notice').hidden, true);
});

test('a draft taken over from another window is checked against the model as this window read it', async (t) => {
  const browser = browserData();
  const a = await opened(t, { storage: browser.open() });
  const world = model();
  world.queue[1] = { ...world.queue[1], revision: 2 }; // this window read the model after e_a1 changed
  world.missing.add('e_gone');
  const b = await opened(t, { world, storage: browser.open() });
  await a.toggle('e_a1', 'confirm').click(); // decided in the window that still shows revision 1
  assert.equal(b.row('e_a1').querySelector('.rv-check').textContent, S.review.checkAgain);
  assert.equal(b.text('.rv-tocheck'), S.review.toCheck(1));

  a.screen.decide({ id: 'e_d4', status: 'suggested', revision: 1 }, 'reject'); // Edges this window's page does not show
  a.screen.decide({ id: 'e_gone', status: 'suggested', revision: 1 }, 'defer');
  await b.server.flush();
  assert.deepEqual(b.server.asked('/api/review/edges/').map((call) => call.path), ['/api/review/edges/e_d4', '/api/review/edges/e_gone'], 'are read one by one, as at a reading of the model');
  assert.deepEqual(b.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent), ['e_gone']);

  b.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' }); // a list on its way: its rows will say what they are
  a.screen.decide({ id: 'e_e5', status: 'suggested', revision: 1 }, 'defer');
  await settled();
  assert.equal(b.server.asked('/api/review/edges/e_e5').length, 0, 'nothing is read one by one before the list is here');
  await b.server.flush();
  assert.equal(b.server.asked('/api/review/edges/e_e5').length, 1);

  b.page.open = false; // on another tab: the draft follows, the reads wait until the tab is shown
  a.screen.decide({ id: 'e_f6', status: 'suggested', revision: 1 }, 'defer');
  await b.server.flush();
  assert.equal(b.server.asked('/api/review/edges/e_f6').length, 0);
  assert.equal(b.screen.draft.has('e_f6'), true);
  b.page.open = true;
  b.screen.show();
  await b.server.flush();
  assert.equal(b.server.asked('/api/review/edges/e_f6').length, 1);
  assert.deepEqual(b.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent), ['e_gone'], 'what this reading found out stays known');
  assert.deepEqual(['e_d4', 'e_gone', 'e_e5'].map((id) => b.server.asked(`/api/review/edges/${id}`).length), [1, 1, 1], 'and is not asked again with every write of the other window');

  b.world.missing.delete('e_gone'); // the Edge is back (a backup was restored) and the page reads the model again
  b.world.others = [edgeRow('e_gone', FLOW_E, HUB2)];
  b.screen.reload();
  for (const heard of b.storage.listeners) heard({ key: KEY, newValue: browser.data.get(KEY), storageArea: b.storage }); // the other window writes meanwhile
  await b.server.flush();
  assert.equal(b.root.querySelector('.rv-gone').hidden, true, 'what the reading before found out is not what this one knows');
});

test('a window whose own draft could not be stored keeps it when another window writes', async (t) => {
  const browser = browserData();
  const a = await opened(t, { storage: browser.open() });
  const b = await opened(t, { storage: browser.open() });
  b.storage.setItem = refuses;
  b.storage.removeItem = refuses;
  await b.toggle('e_b2', 'defer').click();
  assert.equal(b.text('.rv-notice'), S.review.draftUnsaved(1));
  await a.toggle('e_a1', 'confirm').click();
  assert.deepEqual([b.pressed('e_b2'), b.pressed('e_a1')], [['defer'], []], 'its decision is nowhere else: it is not dropped for what the other window stored');
  assert.equal(b.text('.rv-notice'), S.review.draftUnsaved(1));
});

test('each project has its own draft: when the page shows another project the draft is that project\'s', async (t) => {
  const storage = memory({ ...draftOf(['e_a1', 'confirm']), [`${DRAFT_KEY}:/work/other`]: JSON.stringify({ version: 1, entries: [{ edgeId: 'e_b2', decision: 'reject', revision: 1, note: '' }] }) });
  const ui = await opened(t, { storage });
  assert.deepEqual([ui.pressed('e_a1'), ui.pressed('e_b2')], [['confirm'], []]);
  ui.page.project = { projectRoot: '/work/other' };
  ui.screen.reload(); // the page read /api/project again
  await ui.server.flush();
  assert.deepEqual([ui.pressed('e_a1'), ui.pressed('e_b2')], [[], ['reject']]);
  await ui.toggle('e_b2', 'reject').click();
  assert.equal(storage.data.has(`${DRAFT_KEY}:/work/other`), false);
  assert.equal(stored(storage).length, 1, 'the first project\'s draft is untouched');
});

// --- late answers ------------------------------------------------------------------------------------
test('an answer for a lane the viewer left is dropped, whether it is rows or a failure', async (t) => {
  const ui = await opened(t);
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  const [slow] = ui.server.waiting('/api/find');
  assert.equal(ui.rows().length, 0, 'the rows of the lane left are gone at once: nothing of it can be decided meanwhile');
  ui.screen.pick({ kind: 'lane', pair: 'L3-L2', type: 'related_to' });
  const [wanted] = ui.server.waiting('/api/find').filter((call) => call !== slow);
  await ui.server.answer(slow);
  assert.equal(ui.rows().length, 0, 'the late answer draws nothing');
  await ui.server.answer(wanted);
  assert.deepEqual(ui.ids(), ['e_f6', 'e_e5']);

  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  const [failing] = ui.server.waiting('/api/find');
  ui.screen.pick({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' });
  await ui.server.fail(failing, 'STORE_BUSY');
  assert.equal(ui.root.querySelector('.error'), null, 'nor does a late failure show an error box');
  assert.deepEqual(ui.page.failures, []);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);

  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  const [replaced] = ui.server.waiting('/api/find');
  ui.screen.pick({ kind: 'lane', pair: 'L3-L2', type: 'related_to' });
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' }); // back on the lane before its first request ended
  await ui.server.fail(replaced, 'ABORTED'); // what api() says of a request a newer one replaced
  assert.equal(ui.root.querySelector('.error'), null, 'a replaced request is no failure, even for the lane that is shown');
  assert.deepEqual(ui.page.failures, []);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4']);
});

test('an answer for a page the viewer turned away from is dropped', async (t) => {
  const world = model();
  world.queue = Array.from({ length: 120 }, (_, index) => edgeRow(`e_${String(index).padStart(3, '0')}`, REQ_A, HUB1));
  world.lanes = [lane('L2', 'L1', 'depends_on', 120)];
  const ui = await opened(t, { world });
  ui.screen.turn(1);
  const [second] = ui.server.waiting('/api/find');
  ui.screen.pick({ kind: 'view', view: 'rejected' }); // away while page 2 is read...
  ui.screen.pick({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' }); // ...and back: the lane opens at its first page
  const first = ui.server.waiting('/api/find').at(-1);
  assert.deepEqual([second.params.offset, first.params.offset, first.params.pair], [50, 0, 'L2-L1']);
  await ui.server.answer(first);
  assert.deepEqual([ui.ids()[0], ui.rows().length], ['e_000', 50]);
  await ui.server.answer(second);
  assert.deepEqual([ui.ids()[0], ui.rows().length], ['e_000', 50], 'page 2 arrives last and changes nothing');
  assert.equal(ui.text('.rv-range'), S.review.range(1, 50, 120));
  await ui.server.flush();
  assert.deepEqual([ui.ids()[0], ui.rows().length], ['e_000', 50]);
});

test('an answer that arrives after the viewer left the tab draws nothing and touches no address; the tab asks again when it is shown', async (t) => {
  const ui = mount(t);
  ui.screen.show();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  const [first] = ui.server.waiting('/api/find');
  ui.page.open = false; // the viewer chose another tab
  ui.nav.hash = '#flow/n_reqa';
  await ui.server.answer(first);
  assert.equal(ui.rows().length, 0);
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' }); // nothing of the hidden tab can be clicked, but a late call must not read either
  assert.equal(ui.server.waiting('/api/find').length, 0, 'a hidden tab reads no list');
  ui.page.open = true;
  ui.nav.hash = '#review/pair/L3-L1/depends_on';
  ui.screen.show();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4']);

  ui.screen.pick({ kind: 'node', node: 'n_gone' }); // a Node the model does not have
  const [missing] = ui.server.waiting('/api/find');
  ui.page.open = false;
  ui.nav.hash = '#overview/n_reqa';
  await ui.server.answer(missing); // 404, late
  assert.equal(ui.nav.hash, '#overview/n_reqa', 'the other tab\'s address is left alone');
  assert.deepEqual(ui.nav.replaced, []);
  assert.deepEqual(ui.page.toasts, []);
  assert.equal(ui.root.querySelector('.error'), null);
});

test('the evidence that arrives is shown only for the row still selected, on this tab, in this reading of the model', async (t) => {
  const ui = await opened(t);
  const evidence = ui.root.querySelector('.rv-evidence');
  const asked = () => ui.server.asked('/api/review/edges/').map((call) => call.path.split('/').pop());
  assert.deepEqual(asked(), [], 'the cursor has not rested yet');
  assert.equal(ui.timers.waiting[0].ms, EVIDENCE_REST_MS);
  ui.timers.run();
  const [forFirst] = ui.server.waiting('/api/review/edges/');
  ui.screen.select('e_a1'); // the cursor moved on before the answer
  ui.timers.run();
  const [forSecond] = ui.server.waiting('/api/review/edges/').filter((call) => call !== forFirst);
  await ui.server.answer(forFirst);
  assert.doesNotMatch(evidence.textContent, /the whole reason of e_c3/, 'the row that was left');
  await ui.server.answer(forSecond);
  assert.match(evidence.textContent, /the whole reason of e_a1/);

  ui.screen.select('e_c3'); // already read in this reading of the model: shown at once, not asked again
  assert.match(evidence.textContent, /the whole reason of e_c3/);
  assert.deepEqual(asked(), ['e_c3', 'e_a1']);

  // the tab is left while an answer is on the way
  ui.screen.select('e_b2');
  ui.timers.run();
  ui.page.open = false;
  await ui.server.flush();
  assert.doesNotMatch(evidence.textContent, /the whole reason of e_b2/);
  ui.page.open = true;
  ui.screen.show();
  assert.match(evidence.textContent, /the whole reason of e_b2/, 'shown when the tab is back');
  assert.deepEqual(asked(), ['e_c3', 'e_a1', 'e_b2'], 'from the answer that came meanwhile');

  // the model is read again while an answer is on the way: that answer is of the model before
  ui.screen.reload();
  await ui.server.flush(); // the list again; e_b2 stays selected and its evidence is wanted after a rest
  ui.timers.run();
  const [old] = ui.server.waiting('/api/review/edges/');
  const before = ui.server.said(old); // what the model before says
  ui.world.evidenceExtra.e_b2 = { edge: { reason: 'the reason after the change' } };
  ui.screen.reload();
  old.done = true;
  old.resolve(before);
  await settled();
  assert.doesNotMatch(evidence.textContent, /the whole reason of e_b2/, 'an answer of the reading before is not shown');
  await ui.server.flush();
  await ui.rest();
  assert.match(evidence.textContent, /the reason after the change/, 'nor kept: the row asks the model as it is now');
  assert.equal(ui.server.asked('/api/review/edges/e_b2').length, 3);
});

test('moving on before the cursor rests asks for no evidence of the rows passed', async (t) => {
  const ui = await opened(t);
  ui.screen.select('e_a1');
  ui.screen.select('e_b2');
  assert.equal(ui.timers.waiting.length, 1, 'one rest is waited for: the last row\'s');
  await ui.rest();
  assert.deepEqual(ui.server.asked('/api/review/edges/').map((call) => call.path), ['/api/review/edges/e_b2']);
});

test('a summary of an earlier reading of the model does not replace the newer one', async (t) => {
  const ui = await opened(t);
  ui.screen.reload();
  const [older] = ui.server.waiting('/api/review/summary');
  ui.world.queue = ui.world.queue.slice(0, 4);
  ui.screen.reload();
  const [newer] = ui.server.waiting('/api/review/summary').filter((call) => call !== older);
  await ui.server.answer(newer);
  assert.equal(ui.tab.textContent, 'Review 4');
  ui.world.queue = model().queue;
  await ui.server.answer(older); // six rows, of the reading before
  assert.equal(ui.tab.textContent, 'Review 4');
  await ui.server.fail(ui.server.waiting('/api/find')[0] || { resolve() {}, reject() {} }, 'STORE_BUSY').catch(() => {});
});

// --- addresses on the screen -------------------------------------------------------------------------
test('choosing a lane adds an address to the history; an address that names a lane opens it without adding one', async (t) => {
  const ui = await opened(t);
  await ui.root.querySelectorAll('button.rv-lane')[1].click();
  assert.deepEqual(ui.nav.pushed, ['#review/pair/L3-L1/depends_on']);
  assert.equal(ui.screen.address, '#review/pair/L3-L1/depends_on');
  assert.equal(ui.screen.route, 'pair/L3-L1/depends_on');
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4']);
  assert.equal(ui.root.querySelectorAll('button.rv-lane')[1].getAttribute('aria-current'), 'true');
  assert.equal(ui.root.querySelectorAll('button.rv-lane')[0].getAttribute('aria-current'), 'false');

  ui.nav.hash = '#review/pair/L2-L1'; // Back, forward, or a link
  ui.screen.openRoute(['pair', 'L2-L1']);
  await ui.server.flush();
  assert.deepEqual(ui.nav.pushed, ['#review/pair/L3-L1/depends_on'], 'nothing added');
  assert.deepEqual(ui.nav.replaced, []);
  assert.deepEqual(ui.server.asked('/api/find').at(-1).params, { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, pair: 'L2-L1' });
  assert.equal(ui.root.querySelectorAll('button.rv-lane')[0].classList.contains('in-scope'), true, 'the lanes of the pair are marked');
  assert.equal(ui.root.querySelectorAll('button.rv-lane')[1].classList.contains('in-scope'), false);
  assert.deepEqual(ui.page.toasts, []);

  ui.nav.hash = '#review/'; // another spelling of #review: shown as it is, and Back is not trapped by a new entry
  ui.screen.openRoute(['']);
  await ui.server.flush();
  assert.deepEqual([ui.nav.hash, ui.nav.pushed.length, ui.nav.replaced, ui.page.toasts], ['#review/', 1, [], []]);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
});

test('an address that cannot be shown as written is rewritten to what is shown, with a notice', async (t) => {
  const ui = await opened(t);
  const open = async (hash) => {
    ui.nav.hash = hash;
    ui.nav.replaced.length = 0;
    ui.page.toasts.length = 0;
    ui.screen.openRoute(hash.replace(/^#/, '').split('/').slice(1));
    await ui.server.flush();
    return [ui.nav.hash, ui.nav.replaced.length, ui.page.toasts.map(([text]) => text), ui.page.toasts.map(([, tone]) => tone)];
  };
  assert.deepEqual(await open('#review/pair/L9-L1'), ['#review', 1, [S.review.routeMiss.pair], ['info']]);
  assert.deepEqual(await open('#review/pair/L5-L4'), ['#review', 1, [S.review.routeMiss.pair], ['info']], 'a pair the model has no Edge for');
  assert.deepEqual(await open('#review/pair/L2-L1/verifies'), ['#review/pair/L2-L1', 1, [S.review.routeMiss.type], ['info']], 'the pair shows without the type');
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
  assert.deepEqual(await open('#review/pair/L2-L1/likes'), ['#review/pair/L2-L1', 1, [S.review.routeMiss.type], ['info']]);
  assert.deepEqual(await open('#review/view/all'), ['#review', 1, [S.review.routeMiss.view], ['info']]);
  assert.deepEqual(await open('#review/queue'), ['#review', 1, [S.review.routeMiss.form], ['info']]);
  assert.deepEqual(await open('#review/node/n_gone'), ['#review', 1, [S.review.routeMiss.node], ['info']], 'the server does not know the Node');
  assert.deepEqual(await open('#review/reach/aside/n_hub1/n_flowd'), ['#review', 1, [S.review.routeMiss.reach], ['info']], 'a way of another form');
  assert.equal(ui.root.querySelector('.error'), null, 'that is an address to correct, not a failure');
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'the first lane instead');
  assert.deepEqual(await open('#review/node/n_hub2'), ['#review/node/n_hub2', 0, [], []], 'a Node the model has needs no correction');
  assert.deepEqual(ui.ids(), ['e_b2']);
});

test('the empty queue of a Node says that none of its suggested Edges waits here, and names the lists that hold the ones set aside', async (t) => {
  // PRD-003 has one suggested Edge and it was deferred. The model still has it (the Connections tab counts it
  // and offers Review › on its group); the queue, which Review › opens, does not list it.
  const world = model();
  const aside = world.queue.find((row) => row.id === 'e_b2');
  world.queue = world.queue.filter((row) => row !== aside);
  world.deferred.push({ ...aside, defer: { note: null, recordedAt: '2026-11-10T01:30:00.123456Z' } });
  const ui = await opened(t, { world, hash: '#review/node/n_reqc' });
  ui.screen.openRoute(['node', 'n_reqc']);
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/find').at(-1).params.node, 'n_reqc');
  assert.deepEqual(ui.ids(), []);
  assert.equal(ui.text('.rv-list .empty'), S.review.empty.node);
  // The sentence does not say that the Node has no suggested Edge, and it names the two lists by the words of their entries.
  for (const [lang, table, gone] of [['en', S, 'No suggested Edge touches this Node'], ['ko', KO, '이 Node에 닿는 제안 Edge가 없습니다']]) {
    const sentence = table.review.empty.node;
    assert.ok(!sentence.includes(gone), `${lang}: "${gone}" is gone`);
    for (const list of ['deferred', 'batched']) assert.ok(sentence.includes(table.review.entries[list]), `${lang}: the list "${table.review.entries[list]}" is named in "${sentence}"`);
  }
  assert.deepEqual([KO.review.entries.deferred, KO.review.entries.batched], ['보류됨', '배치 대기']);
  // The list it names is where the Edge is.
  ui.screen.openRoute(['view', 'deferred']);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_b2']);
});

// --- the review entry of a break (#review/reach/<dir>/<target>/<node>) ------------------------------------
// A world with a way of two suggested Edges from BIZ-001 down to UX-001: PRD-002 rests on BIZ-001 (e_a1),
// UX-001 on PRD-002 (e_g7). The server gives them nearest the target first.
function wayWorld() {
  const world = model();
  world.queue.push(edgeRow('e_g7', FLOW_D, REQ_B));
  world.ways['down.n_hub1.n_flowd'] = ['e_g7', 'e_a1'].reverse();
  world.ways['up.n_flowd.n_hub1'] = ['e_g7', 'e_a1'];
  return world;
}

async function onWay(t, route, world = wayWorld()) {
  const ui = await opened(t, { world, hash: `#review/${route.join('/')}` });
  ui.screen.openRoute(route);
  return ui;
}

test('the review entry of a break asks for the suggested Edges of its way with reach alone, names both Nodes and the direction, and says that the queue can show fewer', async (t) => {
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd']);
  await settled();
  const [asked] = ui.server.waiting('/api/find');
  assert.deepEqual(asked.params, { kind: 'suggested_edges', view: 'queue', limit: 50, offset: 0, reach: 'down.n_hub1.n_flowd' }, 'no pair, type or node beside it');
  const head = () => ui.root.querySelector('.rv-listhead h3').textContent;
  assert.equal(head(), S.review.head.reach.down('n_hub1', 'n_flowd'), 'before its rows are here the head names the two Nodes by their IDs');
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_a1', 'e_g7'], 'the rows of the way, nearest the target first');
  assert.equal(head(), S.review.head.reach.down('BIZ-001 Outbound flow', 'UX-001 Picking screen'), 'then by their keys and titles, from the rows');
  assert.equal(ui.nav.hash, '#review/reach/down/n_hub1/n_flowd', 'the address stays as written');
  assert.deepEqual(ui.page.toasts, []);
  // The note that the queue can show fewer than the count on the break: the words of P1's entry of a neighbour group.
  assert.equal(ui.text('.rv-listhead .rv-fewer'), S.review.head.fewer);
  for (const [lang, table, fewer] of [['en', S, 'without the ones deferred or held by a batch, so it can show fewer'], ['ko', KO, '보류했거나 배치에 든 것이 빠지므로']]) {
    assert.ok(table.review.head.fewer.includes(fewer), `${lang}: ${table.review.head.fewer}`);
    assert.ok(table.focus.reach.reviewTitle(2, 'X').includes(fewer), `${lang}: the sentence of the break's button says the same`);
    for (const list of ['deferred', 'batched']) assert.ok(table.review.head.fewer.includes(table.review.entries[list]), `${lang}: names the list "${table.review.entries[list]}"`);
  }
  // The list belongs to the queue, as a Node's list does; no lane is marked.
  assert.equal(ui.root.querySelector('button.rv-entry[data-list="queue"]').getAttribute('aria-current'), 'true');
  assert.deepEqual([ui.root.querySelectorAll('.rv-lane').length > 0, ui.root.querySelectorAll('.rv-lane[aria-current="true"]').length], [true, 0]);
  // Its ways back: the reach it belongs to, and the first lane. Both are on the keyboard's way.
  const back = ui.root.querySelector('.rv-listhead .rv-reachback');
  assert.deepEqual([back.textContent, back.getAttribute('tabindex'), ui.root.querySelector('.rv-listhead .rv-wholequeue').getAttribute('tabindex')], [S.review.reachBack.down, null, null]);
  back.click();
  assert.deepEqual(ui.page.addresses, ['#focus/node/n_hub1/down'], 'the Reach down lens of the target (lens-contract.json `values.addresses.reach`)');
  ui.root.querySelector('.rv-listhead .rv-wholequeue').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review');
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'the first lane');

  // Upward, the head says so, and the way back is the Reach up lens.
  const up = await onWay(t, ['reach', 'up', 'n_flowd', 'n_hub1']);
  await up.server.flush();
  assert.equal(up.server.asked('/api/find').at(-1).params.reach, 'up.n_flowd.n_hub1');
  assert.deepEqual(up.ids(), ['e_g7', 'e_a1']);
  assert.equal(up.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.up('UX-001 Picking screen', 'BIZ-001 Outbound flow'));
  up.root.querySelector('.rv-listhead .rv-reachback').click();
  assert.deepEqual(up.page.addresses, ['#focus/node/n_flowd/up']);
  for (const table of [S, KO]) {
    assert.notEqual(table.review.head.reach.down('A', 'B'), table.review.head.reach.up('A', 'B'), 'the direction is said');
    for (const dir of ['down', 'up']) assert.ok(table.review.head.reach[dir]('A-1', 'B-2').includes('A-1') && table.review.head.reach[dir]('A-1', 'B-2').includes('B-2'));
  }
});

test('the queue of a way shows fewer rows than the break counts when Edges of it are deferred or held by a batch, and says where they are when it is empty', async (t) => {
  const world = wayWorld();
  const aside = world.queue.find((row) => row.id === 'e_a1');
  world.queue = world.queue.filter((row) => row !== aside);
  world.deferred.push({ ...aside, defer: { note: null, recordedAt: '2026-11-10T01:30:00.123456Z' } });
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd'], world);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_g7'], 'one of the two: the other is deferred');
  assert.equal(ui.text('.rv-listhead .rv-fewer'), S.review.head.fewer, 'and the head says it can be so');
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('n_hub1', 'UX-001 Picking screen'),
    'a Node no row on screen has is named by its ID');
  world.queue = world.queue.filter((row) => row.id !== 'e_g7');
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), []);
  assert.equal(ui.text('.rv-list .empty'), S.review.empty.reach);
  for (const [lang, table] of [['en', S], ['ko', KO]]) {
    for (const list of ['deferred', 'batched']) assert.ok(table.review.empty.reach.includes(table.review.entries[list]), `${lang}: the list "${table.review.entries[list]}" is named`);
  }
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('n_hub1', 'n_flowd'));
  // A Node that is not in the reach of the target (or the target itself) has no way: an empty list, said the same way.
  const off = await onWay(t, ['reach', 'down', 'n_hub1', 'n_hub1']);
  await off.server.flush();
  assert.deepEqual([off.ids(), off.text('.rv-list .empty')], [[], S.review.empty.reach]);
});

test('a way that names a Node the model does not have, or that the server refuses, is said in the list with its ways back, and no address is rewritten', async (t) => {
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_gone']);
  await ui.server.flush();
  assert.equal(ui.text('.rv-list .rv-reachmiss'), S.review.reachMiss.node('n_hub1', 'n_gone'));
  assert.deepEqual([ui.root.querySelector('.rv-list .error'), ui.root.querySelector('.rv-list .rv-retry')], [null, null], 'not a failure to try again: the same request is answered the same');
  assert.deepEqual([ui.nav.hash, ui.nav.replaced, ui.page.toasts, ui.page.failures], ['#review/reach/down/n_hub1/n_gone', [], [], []]);
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('n_hub1', 'n_gone'), 'the head still names what was asked');
  const [back, whole] = ui.root.querySelectorAll('.rv-list .rv-ways button');
  assert.deepEqual([back.textContent, whole.textContent], [S.review.reachBack.down, S.review.wholeQueue]);
  back.click();
  assert.deepEqual(ui.page.addresses, ['#focus/node/n_hub1/down']);
  whole.click();
  await ui.server.flush();
  assert.deepEqual([ui.nav.hash, ui.ids()], ['#review', ['e_c3', 'e_a1', 'e_b2']]);
  const target = await onWay(t, ['reach', 'up', 'n_gone', 'n_hub1']);
  await target.server.flush();
  assert.equal(target.text('.rv-list .rv-reachmiss'), S.review.reachMiss.node('n_gone', 'n_hub1'), 'an unknown target too');

  // The server refuses the way (INVALID_INPUT): words of their own, the same ways back.
  const refused = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd']);
  await settled();
  await refused.server.fail(refused.server.waiting('/api/find')[0], 'INVALID_INPUT');
  assert.equal(refused.text('.rv-list .rv-reachmiss'), S.review.reachMiss.refused);
  assert.equal(refused.root.querySelectorAll('.rv-list .rv-ways button').length, 2);
  // Another failure is a failure, with [Try again].
  const busy = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd']);
  await settled();
  await busy.server.fail(busy.server.waiting('/api/find')[0], 'STORE_BUSY');
  assert.deepEqual([busy.root.querySelector('.rv-list .rv-reachmiss'), busy.root.querySelector('.rv-list .error').dataset.code], [null, 'STORE_BUSY']);
  busy.root.querySelector('.rv-list .rv-retry').click();
  await busy.server.flush();
  assert.deepEqual(busy.ids(), ['e_a1', 'e_g7']);
  for (const table of [S, KO]) assert.ok(table.review.reachMiss.node('n_a1x', 'n_b2y').includes('n_a1x') && table.review.reachMiss.node('n_a1x', 'n_b2y').includes('n_b2y'));
});

test('decisions taken on a way work as in any narrowed list: one draft for every list, each row in the tray linked to its lane', async (t) => {
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd']);
  await ui.server.flush();
  ui.toggle('e_g7', 'confirm').click();
  ui.toggle('e_a1', 'defer').click();
  await settled();
  assert.deepEqual(stored(ui.storage).map(({ edgeId, decision }) => [edgeId, decision]), [['e_g7', 'confirm'], ['e_a1', 'defer']]);
  assert.equal(ui.nav.hash, '#review/reach/down/n_hub1/n_flowd', 'a decision moves nowhere');
  assert.deepEqual([ui.pressed('e_g7'), ui.pressed('e_a1')], [['confirm'], ['defer']]);
  // The same draft in the lane of the queue the row is in.
  ui.screen.pick({ kind: 'lane', pair: 'L2-L1', type: 'depends_on' });
  await ui.server.flush();
  assert.deepEqual(ui.pressed('e_a1'), ['defer']);
  // And back on the way (Back): the decisions are where they were.
  ui.nav.hash = '#review/reach/down/n_hub1/n_flowd';
  ui.screen.openRoute(['reach', 'down', 'n_hub1', 'n_flowd']);
  await ui.server.flush();
  assert.deepEqual([ui.pressed('e_g7'), ui.pressed('e_a1')], [['confirm'], ['defer']]);
});

test('the head of a way names its Nodes as the rows read now name them', async (t) => {
  const world = wayWorld();
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd'], world);
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('BIZ-001 Outbound flow', 'UX-001 Picking screen'));
  const renamed = { ...HUB1, title: 'Outbound flow, renamed' };
  world.queue = world.queue.map((row) => (row.to.id === 'n_hub1' ? { ...row, to: renamed } : row));
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_a1', 'e_g7'], 'the same rows, the same counts');
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('BIZ-001 Outbound flow, renamed', 'UX-001 Picking screen'));
});

test('the head of a way names a Node no row has at an end by the name its opener gave, else by its ID', async (t) => {
  // The way from PRD-001 down to UX-001 holds one suggested Edge, between PRD-002 and UX-001: no row has PRD-001.
  const world = wayWorld();
  world.ways['down.n_reqa.n_flowd'] = ['e_g7'];
  const bare = await onWay(t, ['reach', 'down', 'n_reqa', 'n_flowd'], world);
  await bare.server.flush();
  assert.equal(bare.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('n_reqa', 'UX-001 Picking screen'), 'an address opened by itself: the ID');
  const ui = mount(t, { world, hash: '#review/reach/down/n_reqa/n_flowd' });
  ui.screen.knowNames([['n_reqa', 'PRD-001 Return intake'], ['n_flowd', 'UX-001 the name the opener knew'], ['n_x', ''], [7, 'not an ID'], 'no pair']);
  ui.screen.show();
  ui.screen.openRoute(['reach', 'down', 'n_reqa', 'n_flowd']);
  await settled();
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('PRD-001 Return intake', 'UX-001 the name the opener knew'), 'before the rows: the names given');
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-listhead h3').textContent, S.review.head.reach.down('PRD-001 Return intake', 'UX-001 Picking screen'), 'a row\'s name goes first');
  assert.deepEqual([...ui.screen.names.keys()], ['n_reqa', 'n_flowd'], 'only names of IDs are kept');
  // The tab keeps the latest 64.
  ui.screen.knowNames(Array.from({ length: 70 }, (_, at) => [`n_more_${at}`, `M-${at}`]));
  assert.deepEqual([ui.screen.names.size, ui.screen.names.has('n_reqa'), ui.screen.names.get('n_more_69')], [64, false, 'M-69']);
});

test('an answer for a way the viewer has left draws nothing; a way named again is asked again', async (t) => {
  const ui = await onWay(t, ['reach', 'down', 'n_hub1', 'n_flowd']);
  await settled();
  const [late] = ui.server.waiting('/api/find').filter((call) => call.params.reach);
  ui.screen.pick({ kind: 'top' });
  await ui.server.flush();
  await ui.server.answer(late);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'the first lane stays');
  assert.equal(ui.root.querySelector('.rv-listhead .rv-fewer'), null, 'and its head');
});

test('a lane named before the lanes are known is checked when they are', async (t) => {
  const ui = mount(t, { hash: '#review/pair/L5-L4/depends_on' });
  ui.screen.openRoute(['pair', 'L5-L4', 'depends_on']);
  await settled();
  assert.equal(ui.nav.hash, '#review/pair/L5-L4/depends_on', 'not judged before the summary is here');
  const [early] = ui.server.waiting('/api/find');
  assert.equal(early.params.pair, 'L5-L4');
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  assert.equal(ui.nav.hash, '#review');
  assert.deepEqual(ui.page.toasts, [[S.review.routeMiss.pair, 'info']]);
  await ui.server.answer(early); // the empty page of the pair that is not shown any more
  assert.equal(ui.root.querySelector('.rv-list .empty'), null);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
});

test('the Review tab never writes or comments on an address that is not its own', async (t) => {
  const ui = mount(t, { hash: '#review/pair/L5-L4' });
  ui.screen.openRoute(['pair', 'L5-L4']);
  await settled();
  ui.page.open = false; // the viewer left before the summary came
  ui.nav.hash = '#steps/n_lane1';
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#steps/n_lane1');
  assert.deepEqual([ui.nav.replaced, ui.nav.pushed, ui.page.toasts], [[], [], []]);

  ui.page.open = true; // back by the tab button: app.mjs wrote the screen's address first
  ui.nav.hash = ui.screen.address;
  ui.screen.show();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review', 'now it is corrected');
  assert.deepEqual(ui.page.toasts, [[S.review.routeMiss.pair, 'info']]);

  ui.page.toasts.length = 0;
  ui.nav.replaced.length = 0;
  ui.nav.hash = '#flow/n_reqa'; // the tab is on screen but the address is another tab's (a pick that did not push)
  ui.screen.openRoute(['pair', 'L9-L9']);
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#flow/n_reqa');
  assert.deepEqual([ui.nav.replaced, ui.page.toasts], [[], []]);
});

// --- keyboard ----------------------------------------------------------------------------------------
test('the arrow keys walk the rows, C, R and D decide the selected row, Enter opens its evidence and Esc returns', async (t) => {
  const ui = await opened(t);
  const list = ui.root.querySelector('.rv-list');
  const open = (id) => ui.row(id).querySelector('button.rv-open');
  const stops = () => ui.root.querySelectorAll('.rv-list button').filter((button) => button.getAttribute('tabindex') === '0').map((button) => button.className);
  assert.equal(open('e_c3').getAttribute('aria-current'), 'true');
  assert.deepEqual(stops(), ['rv-open', 'rv-d rv-d-confirm', 'rv-d rv-d-reject', 'rv-d rv-d-defer'], 'Tab stops at the selected row only: its Edge, then its three decisions');

  let event = await list.fire('keydown', { key: 'ArrowDown', target: open('e_c3') });
  assert.equal(event.defaultPrevented, true, 'the list does not scroll under the key');
  assert.equal(ui.screen.selected, 'e_a1');
  assert.equal(focused(), open('e_a1'));
  assert.deepEqual([open('e_c3').getAttribute('aria-current'), open('e_a1').getAttribute('aria-current')], ['false', 'true']);
  assert.deepEqual([open('e_c3').getAttribute('tabindex'), open('e_a1').getAttribute('tabindex')], ['-1', '0']);
  assert.equal(ui.row('e_a1').classList.contains('on'), true);
  assert.equal(ui.row('e_c3').classList.contains('on'), false);
  await list.fire('keydown', { key: 'End', target: open('e_a1') });
  assert.equal(ui.screen.selected, 'e_b2');
  await list.fire('keydown', { key: 'ArrowDown', target: open('e_b2') });
  assert.equal(ui.screen.selected, 'e_b2', 'the last row is the last');
  await list.fire('keydown', { key: 'Home', target: open('e_b2') });
  await list.fire('keydown', { key: 'ArrowUp', target: open('e_c3') });
  assert.equal(ui.screen.selected, 'e_c3');

  event = await list.fire('keydown', { key: 'c', target: open('e_c3') });
  assert.equal(event.defaultPrevented, true);
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);
  await list.fire('keydown', { key: 'R', target: ui.toggle('e_c3', 'confirm') }); // Caps Lock, and from a decision button
  assert.deepEqual(ui.pressed('e_c3'), ['reject']);
  await list.fire('keydown', { key: 'd', target: open('e_c3') });
  assert.deepEqual(ui.pressed('e_c3'), ['defer']);
  for (const fields of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { isComposing: true }, { repeat: true }]) {
    event = await list.fire('keydown', { key: 'c', target: open('e_c3'), ...fields });
    assert.deepEqual(ui.pressed('e_c3'), ['defer'], `${Object.keys(fields)[0]}: Ctrl+C copies, a held key does not flip the decision`);
    assert.equal(event.defaultPrevented, false);
  }
  event = await list.fire('keydown', { key: 'x', target: open('e_c3') });
  assert.equal(event.defaultPrevented, false, 'other keys are the browser\'s');

  assert.equal(ui.server.asked('/api/review/edges/').length, 0);
  event = await list.fire('keydown', { key: 'Enter', target: open('e_c3') });
  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.server.asked('/api/review/edges/').length, 1, 'asked at once, without the rest');
  assert.equal(focused(), ui.screen.evidenceBox, 'the keyboard is in the evidence');
  assert.equal(ui.root.dataset.pane, 'evidence', 'a narrow window shows the evidence column');
  await ui.server.flush();
  const evidence = ui.root.querySelector('.rv-evidence');
  event = await evidence.fire('keydown', { key: 'r' });
  assert.deepEqual(ui.pressed('e_c3'), ['reject'], 'decided from the evidence too');
  assert.deepEqual(evidence.querySelectorAll('.rv-decide button').filter((button) => button.getAttribute('aria-pressed') === 'true').map((button) => button.dataset.decision), ['reject']);
  for (const fields of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { isComposing: true }, { repeat: true }]) {
    event = await evidence.fire('keydown', { key: 'c', ...fields });
    assert.deepEqual(ui.pressed('e_c3'), ['reject'], `${Object.keys(fields)[0]} in the evidence: Ctrl+C copies the reason and decides nothing`);
    assert.equal(event.defaultPrevented, false);
  }
  event = await evidence.fire('keydown', { key: 'Escape', isComposing: true }); // Esc that ends a composition is the IME's
  assert.deepEqual([event.defaultPrevented, ui.root.dataset.pane], [false, 'evidence']);
  event = await evidence.fire('keydown', { key: 'Escape' });
  assert.equal(event.defaultPrevented, true);
  assert.equal(focused(), open('e_c3'), 'back on the row it came from');
  assert.equal(ui.root.dataset.pane, 'list');

  await list.fire('keydown', { key: 'Enter', target: ui.toggle('e_c3', 'reject') });
  assert.notEqual(focused(), ui.screen.evidenceBox, 'Enter on a decision button presses that button, nothing more');
});

test('the letter of a key: its own when the layout gives a Latin one, else the one printed on the key', () => {
  assert.equal(keyLetter({ key: 'c', code: 'KeyC' }), 'c');
  assert.equal(keyLetter({ key: 'C', code: 'KeyC' }), 'c', 'Caps Lock or Shift');
  assert.deepEqual(['ㅊ:KeyC', 'ㄱ:KeyR', 'ㅇ:KeyD', 'ㄲ:KeyR'].map((pair) => keyLetter({ key: pair.split(':')[0], code: pair.split(':')[1] })), ['c', 'r', 'd', 'r'],
    'Hangul mode: the jamo of the key, with or without Shift');
  assert.equal(keyLetter({ key: 'с', code: 'KeyC' }), 'c', 'Cyrillic');
  assert.equal(keyLetter({ key: 'j', code: 'KeyC' }), 'j', 'Dvorak: the C key types j, and j it is');
  assert.equal(keyLetter({ key: 'c', code: 'KeyI' }), 'c', 'Dvorak: c is on the I key');
  assert.equal(keyLetter({ key: 'a', code: 'KeyQ' }), 'a', 'AZERTY');
  for (const event of [{ key: 'ㅊ', code: 'Digit1' }, { key: 'ㅊ' }, { key: 'ㅊ', code: '' }, { key: 'Process', code: 'KeyC' }, { key: 'Unidentified', code: 'KeyC' },
    { key: 'Dead', code: 'KeyC' }, { key: 'Enter', code: 'Enter' }, { key: '/', code: 'Slash' }, { key: ';', code: 'KeyC' }, { key: 'é', code: 'Digit2' }, { code: 'KeyC' }, {}]) {
    assert.equal(keyLetter(event), '', JSON.stringify(event));
  }
});

test('C, R and D decide under a keyboard layout that gives no Latin letters, and an IME that is composing keeps its keys', async (t) => {
  const ui = await opened(t);
  const list = ui.root.querySelector('.rv-list');
  const open = ui.row('e_c3').querySelector('button.rv-open');
  const key = (fields, box = list, target = open) => box.fire('keydown', { target, ...fields });
  let event = await key({ key: 'ㅊ', code: 'KeyC' }); // Hangul mode, outside a text field: the jamo with the code of the key
  assert.equal(event.defaultPrevented, true);
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);
  await key({ key: 'ㄱ', code: 'KeyR' });
  assert.deepEqual(ui.pressed('e_c3'), ['reject']);
  await key({ key: 'ㅇ', code: 'KeyD' });
  assert.deepEqual(ui.pressed('e_c3'), ['defer']);
  await key({ key: 'с', code: 'KeyC' }); // a Cyrillic layout
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);

  await key({ key: 'e', code: 'KeyD' }); // Dvorak: the key marked D types e
  await key({ key: 'j', code: 'KeyC' });
  assert.deepEqual(ui.pressed('e_c3'), ['confirm'], 'a layout with Latin letters keeps its own: the letter typed decides, not the place of the key');
  await key({ key: 'r', code: 'KeyO' }); // Dvorak: r is on the key marked O
  assert.deepEqual(ui.pressed('e_c3'), ['reject']);

  const guarded = { 'an IME composing': { isComposing: true }, 'keyCode 229': { keyCode: 229 }, 'the key Process': { key: 'Process', keyCode: 229 }, Ctrl: { ctrlKey: true },
    Cmd: { metaKey: true }, Alt: { altKey: true }, 'a held key': { repeat: true }, 'the note field': { target: ui.root.querySelector('#rv-note') },
    'a key that is no letter': { code: 'Digit3' }, 'no code': { code: '' } };
  for (const [name, fields] of Object.entries(guarded)) {
    event = await key({ key: 'ㅊ', code: 'KeyC', ...fields });
    assert.deepEqual([ui.pressed('e_c3'), event.defaultPrevented], [['reject'], false], `no decision with ${name}`);
  }
  event = await key({ key: 'ArrowDown', keyCode: 229 }); // nor do the arrows move while a syllable is being put together
  assert.deepEqual([ui.screen.selected, event.defaultPrevented], ['e_c3', false]);

  await list.fire('keydown', { key: 'Enter', target: open });
  await ui.server.flush();
  const evidence = ui.root.querySelector('.rv-evidence');
  await key({ key: 'ㅇ', code: 'KeyD' }, evidence, evidence);
  assert.deepEqual(ui.pressed('e_c3'), ['defer'], 'in the evidence panel too');
  for (const [name, fields] of Object.entries(guarded).filter(([, item]) => !item.target)) {
    event = await key({ key: 'ㅊ', code: 'KeyC', ...fields }, evidence, evidence);
    assert.deepEqual([ui.pressed('e_c3'), event.defaultPrevented], [['defer'], false], `no decision in the evidence with ${name}`);
  }
  event = await key({ key: 'Escape', keyCode: 229 }, evidence, evidence);
  assert.deepEqual([event.defaultPrevented, ui.root.dataset.pane], [false, 'evidence']);
});

test('an Edge that would close a cycle with what is confirmed now is marked on its row and in its evidence, apart from the reverse pair, and nothing is switched off', async (t) => {
  const world = model();
  world.queue[0] = { ...world.queue[0], closesCycle: true }; // e_c3: the way back is longer than one Edge, so there is no reverse Edge
  world.queue[1] = { ...world.queue[1], reverse: { id: 'e_back', type: 'depends_on', status: 'suggested', cycle: true } }; // e_a1: a pair, nothing confirmed yet
  world.queue[2] = { ...world.queue[2], closesCycle: true, reverse: { id: 'e_conf', type: 'implements', status: 'confirmed', cycle: true } }; // e_b2: both
  const ui = await opened(t, { world });
  const mark = ui.row('e_c3').querySelector('.rv-closes');
  assert.equal(mark.textContent, S.review.closesCycle);
  assert.equal(mark.getAttribute('title'), S.review.closesCycleTitle);
  assert.equal(mark.classList.contains('err'), true, 'an alarm, not a hint');
  assert.equal(ui.row('e_c3').querySelector('.rv-reverse'), null, 'no reverse Edge is needed for it');
  assert.equal(ui.row('e_a1').querySelector('.rv-closes'), null, 'a pair that would close a cycle only if both were confirmed is not marked so');
  assert.match(ui.row('e_a1').querySelector('.rv-reverse').textContent, new RegExp(S.review.cycleNote));
  assert.equal(ui.row('e_b2').querySelector('.rv-closes').textContent, S.review.closesCycle);
  assert.equal(ui.row('e_b2').querySelector('.rv-reverse .badge.err'), null, 'the pair\'s own alarm waits for the draft');

  assert.deepEqual(ui.row('e_c3').querySelectorAll('.rv-decide button').map((button) => button.disabled), [false, false, false], 'the decision stays the viewer\'s');
  await ui.toggle('e_c3', 'confirm').click();
  assert.deepEqual(stored(ui.storage).map((entry) => [entry.edgeId, entry.decision]), [['e_c3', 'confirm']]);
  assert.equal(ui.row('e_c3').querySelector('.rv-closes').textContent, S.review.closesCycle, 'and the mark stays beside it');
  await ui.toggle('e_b2', 'confirm').click();
  assert.equal(ui.row('e_b2').querySelector('.rv-reverse .badge.err').textContent, S.review.cycleBoth);
  assert.equal(ui.row('e_b2').querySelectorAll('.rv-closes').length, 1, 'two alarms, each its own');

  ui.screen.select('e_c3', { now: true });
  await ui.rest();
  const evidence = ui.root.querySelector('.rv-evidence');
  assert.equal(evidence.querySelector('.rv-flags .rv-closes').textContent, S.review.closesCycle);
  const note = evidence.querySelector('.rv-closesnote');
  assert.equal(note.textContent, S.review.closesCycleNote('PRD-001', 'BIZ-001'));
  assert.equal(note.getAttribute('role'), 'note');
  assert.deepEqual(evidence.querySelectorAll('.rv-decide button').map((button) => button.disabled), [false, false, false]);
  ui.screen.select('e_a1', { now: true });
  await ui.rest();
  assert.deepEqual([evidence.querySelector('.rv-closes'), evidence.querySelector('.rv-closesnote')], [null, null]);

  ui.world.evidenceExtra.e_b2 = { edge: { status: 'confirmed' } }; // confirmed elsewhere since: the Edge lies on a confirmed cycle
  ui.screen.select('e_b2', { now: true });
  await ui.rest();
  assert.equal(evidence.querySelector('.rv-closesnote').textContent, S.review.closesCycleOn);

  for (const strings of [S, KO]) {
    const said = [strings.review.closesCycle, strings.review.closesCycleTitle, strings.review.closesCycleNote('A-001', 'B-002'), strings.review.closesCycleOn];
    assert.equal(new Set([...said, strings.review.cycleBoth, strings.review.cycleNote]).size >= 5, true, 'not the words of the reverse pair');
    assert.match(said[2], /A-001/);
    assert.match(said[2], /B-002/);
    assert.match(said[1] + said[2], /inspan compile/);
  }
  assert.match(KO.review.closesCycle, /순환/);
});

test('a key typed into the note is text, not a decision', async (t) => {
  const ui = await opened(t);
  await ui.toggle('e_c3', 'confirm').click();
  await ui.root.querySelector('.rv-evidence').fire('keydown', { key: 'r', target: ui.root.querySelector('#rv-note') });
  await ui.root.querySelector('.rv-list').fire('keydown', { key: 'd', target: ui.root.querySelector('#rv-note') });
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);
  // The same holds for any field a letter is typed or chosen in, should the list or the evidence come to hold one.
  for (const tag of ['input', 'select', 'textarea']) {
    for (const box of ['.rv-list', '.rv-evidence']) await ui.root.querySelector(box).fire('keydown', { key: 'r', target: ui.dom.el(tag) });
  }
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);
  await ui.root.querySelector('.rv-list').fire('keydown', { key: 'r', target: ui.dom.el('div') });
  assert.deepEqual(ui.pressed('e_c3'), ['reject'], 'from anything else the key decides');
});

test('the arrow keys walk the lanes and their folds; what a fold hides is skipped', async (t) => {
  const ui = await opened(t);
  const body = ui.root.querySelector('.rv-lanebody');
  const all = body.querySelectorAll('button');
  const [first, second, relatedFold, relatedLane, doneFold, doneLane] = all;
  const stop = () => all.filter((button) => button.getAttribute('tabindex') === '0');
  assert.deepEqual(stop(), [first], 'one stop for Tab: the lane shown');
  let event = await body.fire('keydown', { key: 'ArrowDown', target: first });
  assert.equal(event.defaultPrevented, true);
  assert.equal(focused(), second);
  assert.deepEqual(stop(), [second]);
  await body.fire('keydown', { key: 'ArrowDown', target: second });
  assert.equal(focused(), relatedFold);
  await body.fire('keydown', { key: 'ArrowDown', target: relatedFold });
  assert.equal(focused(), doneFold, 'the folded lane is not a stop');
  await relatedFold.click();
  await body.fire('keydown', { key: 'ArrowDown', target: relatedFold });
  assert.equal(focused(), relatedLane, 'open, it is');
  await doneFold.click();
  await body.fire('keydown', { key: 'End', target: relatedLane });
  assert.equal(focused(), doneLane);
  await body.fire('keydown', { key: 'ArrowDown', target: doneLane });
  assert.equal(focused(), doneLane);
  await body.fire('keydown', { key: 'ArrowUp', target: doneLane });
  assert.equal(focused(), doneFold);
  await body.fire('keydown', { key: 'Home', target: doneFold });
  assert.equal(focused(), first);
  event = await body.fire('keydown', { key: 'ArrowDown', target: first, ctrlKey: true });
  assert.equal(event.defaultPrevented, false);
  assert.equal(focused(), first);
  for (const button of all) assert.equal(button.localName, 'button', 'Enter and Space open a lane as they press any button');
  assert.equal(ui.root.querySelector('.rv-lanes').getAttribute('aria-label'), S.review.lanes);
  assert.equal(ui.root.querySelector('.rv-center').getAttribute('aria-label'), S.review.list);
  assert.equal(ui.root.querySelector('.rv-tray').getAttribute('aria-label'), S.review.tray);
});

test('the row of lists is one stop for Tab; the arrow keys walk it, and the list shown is the stop', async (t) => {
  const ui = await opened(t);
  const group = ui.root.querySelector('.rv-entries');
  const all = group.querySelectorAll('button.rv-entry');
  const [queue, batched, deferred, rejected] = all;
  const stop = () => all.filter((button) => button.getAttribute('tabindex') === '0');
  assert.deepEqual(stop(), [queue], 'one stop for Tab: the list shown');
  queue.focus();
  let event = await group.fire('keydown', { key: 'ArrowRight', target: queue });
  assert.equal(event.defaultPrevented, true);
  assert.ok(focusOn(batched));
  assert.deepEqual(stop(), [batched]);
  await group.fire('keydown', { key: 'End', target: batched });
  assert.ok(focusOn(rejected));
  await group.fire('keydown', { key: 'ArrowRight', target: rejected });
  assert.ok(focusOn(rejected), 'the row does not wrap');
  await group.fire('keydown', { key: 'ArrowLeft', target: rejected });
  assert.ok(focusOn(deferred));
  await group.fire('keydown', { key: 'Home', target: deferred });
  assert.ok(focusOn(queue));
  event = await group.fire('keydown', { key: 'ArrowRight', target: queue, altKey: true });
  assert.equal(event.defaultPrevented, false, 'Alt with an arrow is the browser\'s');
  assert.ok(focusOn(queue));
  event = await group.fire('keydown', { key: 'ArrowDown', target: queue });
  assert.equal(event.defaultPrevented, false, 'the row runs left to right');

  // Opening a list from the keyboard keeps the keyboard on its entry, which is then the stop.
  rejected.focus();
  await rejected.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/rejected');
  assert.ok(focusOn(rejected));
  assert.deepEqual(stop(), [rejected]);
  // A lane chosen afterwards makes the queue the list shown again.
  await ui.root.querySelector('button.rv-lane').click();
  await ui.server.flush();
  assert.deepEqual(stop(), [queue]);
  assert.equal(queue.getAttribute('aria-current'), 'true');
  // In a narrow window the list takes the place of the lanes column, entries included: the list takes the keyboard.
  ui.page.narrow = true;
  deferred.focus();
  await deferred.click();
  await ui.server.flush();
  assert.ok(focusOn(ui.root.querySelector('.rv-list')));
});

test('under 1024 px one column shows at a time: choosing a lane shows the list, a row its evidence, and "back" the list again', async (t) => {
  const ui = await opened(t);
  const [lanes, list, evidence] = ui.root.querySelectorAll('.rv-panes button');
  assert.deepEqual([lanes, list, evidence].map((button) => button.getAttribute('aria-pressed')), ['false', 'true', 'false']);
  await lanes.click();
  assert.equal(ui.root.dataset.pane, 'lanes');
  assert.deepEqual([lanes, list, evidence].map((button) => button.getAttribute('aria-pressed')), ['true', 'false', 'false']);
  await ui.root.querySelectorAll('button.rv-lane')[1].click();
  assert.equal(ui.root.dataset.pane, 'list');
  await ui.server.flush();
  await ui.row('e_d4').querySelector('button.rv-open').click();
  assert.equal(ui.root.dataset.pane, 'evidence');
  await ui.root.querySelector('.rv-evidence button.rv-back').click();
  assert.equal(ui.root.dataset.pane, 'list');
  assert.equal(focused(), ui.row('e_d4').querySelector('button.rv-open'));
});

// --- evidence ----------------------------------------------------------------------------------------
test('the evidence panel stands in the edit slot of a details panel', async (t) => {
  const ui = await opened(t);
  assert.ok(ui.screen.detail instanceof DetailPanel);
  assert.equal(ui.screen.detail.editSlot(), ui.screen.evidenceBox);
  assert.equal(ui.screen.evidenceBox.parentElement, ui.screen.detail.root);
  assert.equal(ui.screen.evidenceBox.classList.contains('edit-slot'), true);
  assert.equal(ui.screen.detail.root.children.length, 1, 'a panel that shows no Node shows the slot alone');
  assert.equal(ui.screen.evidenceBox.getAttribute('aria-label'), S.review.evidence);
  assert.equal(ui.text('.rv-evidence .loading'), S.status.loading, 'the first row is selected: its evidence is on the way');

  const plain = new DetailPanel(ui.dom.el('div'), { onNavigate() {}, toast() {} }); // every other panel keeps its placeholder
  assert.equal(plain.root.children.length, 2);
  assert.equal(plain.root.children[0].textContent, S.emptyDetail);
  assert.equal(plain.editSlot().getAttribute('title'), S.editSlot);
  assert.notEqual(plain.editSlot(), plain.editSlot());
});

test('the evidence shows both Nodes, the whole reason, the creating ChangeSet and the sections it cites; code as a path and unit names only', async (t) => {
  const world = model();
  world.evidenceExtra.e_c3 = {
    sourceRefs: ['sec_doc1 the rule', 'sec_code1', 'scan:inventory', 'gui:a note'],
    evidence: { sectionTotal: 2, unresolved: ['scan:inventory', 'gui:a note'], sections: [
      { id: 'sec_doc1', path: 'docs/rules.md', anchor: 'wave', headingPath: ['Rules', 'Wave picking'], wholeFile: false, artifactId: null, units: [], unitTotal: 0 },
      { id: 'sec_code1', path: 'backend/src/WaveService.java', anchor: null, headingPath: [], wholeFile: true, artifactId: 'a_0001', units: ['WaveService', 'plan', 'release'], unitTotal: 7 }] } };
  const net = installFetch((url) => ({ result: { text: `text of ${url}` }, gui: {} }));
  t.after(net.remove);
  const ui = await opened(t, { world });
  await ui.rest();
  const evidence = ui.root.querySelector('.rv-evidence');
  assert.deepEqual(evidence.querySelector('.rv-evedge').children.map((child) => child.textContent), ['e_c3', 'depends_on', 'suggested', 'rev 1', S.review.origin('ai')]);

  const [from, to] = evidence.querySelectorAll('.rv-nodecard');
  assert.match(from.querySelector('h4').textContent, new RegExp(`^${S.review.from}L2PRD-001requirement · draft · rev 1$`));
  assert.equal(from.querySelector('.rv-nodetitle').textContent, 'Return intake');
  assert.equal(from.querySelector('.summary').textContent, 'summary of PRD-001');
  assert.match(to.querySelector('h4').textContent, new RegExp(`^${S.review.to.replace(/[()]/g, '\\$&')}L1BIZ-001requirement · draft · rev 2$`));
  assert.equal(to.querySelector('.summary'), null, 'a Node without a summary shows none');
  assert.equal(to.querySelector('details'), null, 'nor an empty content');
  const content = from.querySelector('details');
  assert.equal(content.querySelector('.rv-contentbody').children.length, 0, 'the content is drawn when it is opened');
  content.open = true;
  await content.fire('toggle');
  assert.match(content.querySelector('.rv-contentbody').textContent, /content of PRD-001/);
  await from.querySelector('button.rv-openflow').click();
  assert.deepEqual(ui.page.opened, ['n_reqa']);

  assert.equal(evidence.querySelector('.rv-fullreason').textContent, 'the whole reason of e_c3', 'not the 240 characters of the row');
  const cards = evidence.querySelectorAll('section.card');
  const reason = cards.find((card) => card.querySelector('.rv-fullreason'));
  assert.equal(reason.querySelector('button.cli').getAttribute('title').split('\n')[1], 'inspan log --entity edge --target e_c3 --project /work/app');
  const change = cards.find((card) => card.querySelector('dl.facts'));
  assert.deepEqual(change.querySelectorAll('dd').map((dd) => dd.textContent).filter((text) => !/^2026/.test(text)), ['chg_0001', 'b_001: modelled the returns', 'op_edge_005']);
  assert.deepEqual(change.querySelectorAll('dt').map((dt) => dt.textContent), ['ChangeSet', S.review.changeSummary, S.review.applied, S.review.operation]);
  assert.equal(change.querySelector('button.cli').getAttribute('title').split('\n')[1], 'inspan trace chg_0001 --project /work/app');

  const sections = evidence.querySelector('.rv-sections');
  assert.equal(sections.querySelector('h4').textContent, `${S.review.sections} 2`);
  assert.equal(sections.querySelector('.rv-fallback'), null, 'cited by the operation itself');
  const file = sections.querySelector('.rv-file');
  assert.equal(file.querySelector('code.path').textContent, 'backend/src/WaveService.java');
  assert.deepEqual(file.querySelectorAll('.rv-unit').map((unit) => unit.textContent), ['WaveService', 'plan', 'release'], 'the names of its units');
  assert.match(file.textContent, new RegExp(`\\${S.review.unitsMore(4)}$`), 'and how many more it has');
  assert.equal(file.querySelector('details'), null, 'a code file cannot be opened: there is nothing to open');
  assert.equal(file.querySelector('pre'), null);
  const doc = sections.querySelector('details.srcsec');
  assert.match(doc.querySelector('summary').textContent, /^docs\/rules\.md · Rules \/ Wave picking$/);
  assert.deepEqual(net.asked, [], 'no text is read before a document section is opened');
  doc.open = true;
  await doc.fire('toggle');
  assert.deepEqual(net.asked, ['/api/bulk/sections/sec_doc1'], 'the document section, as the Source tab reads it; never the code file');
  assert.equal(doc.querySelector('pre').textContent, 'text of /api/bulk/sections/sec_doc1');
  assert.deepEqual(sections.querySelectorAll('ul.cited li').map((item) => item.textContent), ['scan:inventory', 'gui:a note'], 'references that name no section, as written');
});

test('sections that only stand in for a missing citation are marked as a fallback; a missing ChangeSet and an unread ledger are said', async (t) => {
  const world = model();
  const section = { id: 'sec_b1', path: 'docs/batch.md', anchor: null, headingPath: ['Batch'], wholeFile: false, artifactId: null, units: [], unitTotal: 0 };
  world.evidenceExtra.e_c3 = { evidence: { fallback: true, batchId: 'b_065', sections: [section], sectionTotal: 140 } };
  world.evidenceExtra.e_a1 = { changeSet: null, evidence: { ledger: false, unresolved: ['sec_zz'] } };
  world.evidenceExtra.e_b2 = { evidence: { error: { code: 'STORE_ERROR', message: 'ledger moved' }, unresolved: ['sec_doc1'] } };
  const ui = await opened(t, { world });
  await ui.rest();
  const sections = () => ui.root.querySelector('.rv-sections');
  assert.equal(sections().classList.contains('fallback'), true);
  assert.equal(sections().querySelector('.rv-fallback').textContent, S.review.fallback);
  assert.equal(sections().querySelector('.rv-fallbacknote').textContent, S.review.fallbackNote('b_065'));
  assert.match(S.review.fallbackNote('b_065'), /b_065/);
  assert.equal(sections().querySelector('h4 > span').textContent, `${S.review.sections} 140`);
  assert.match(sections().textContent, new RegExp(S.review.sectionsMore(139).replace('.', '\\.')), 'more sections than the answer lists');

  ui.screen.select('e_a1');
  await ui.rest();
  assert.equal(sections().classList.contains('fallback'), false);
  assert.equal(sections().querySelector('.rv-fallback'), null);
  assert.match(sections().textContent, new RegExp(S.review.noLedger.replace('.', '\\.')));
  const cards = ui.root.querySelectorAll('.rv-evidence section.card');
  assert.ok(cards.some((card) => card.textContent === S.review.changeSet + S.review.noChangeSet));
  assert.equal(ui.root.querySelector('.rv-evidence dl.facts'), null);

  ui.screen.select('e_b2');
  await ui.rest();
  const failed = sections().querySelector('.rv-everror');
  assert.match(failed.textContent, /could not be read/);
  assert.equal(failed.dataset.code, 'STORE_ERROR');
  assert.equal(failed.classList.contains('error'), false, 'the Edge itself was read: this is no failed pane to read again');
  assert.equal(sections().querySelector('.rv-fallback'), null);

  ui.world.evidenceExtra.e_b2 = {};
  ui.screen.reload();
  await ui.server.flush();
  await ui.rest();
  assert.match(sections().textContent, new RegExp(`${S.review.sections} 0${S.review.sectionsNone.replace('.', '\\.')}$`));
});

test('the evidence carries the row\'s decision, its "check again" mark and its reverse Edge', async (t) => {
  const world = model();
  world.queue[0] = { ...world.queue[0], reverse: { id: 'e_a1', type: 'depends_on', status: 'suggested', cycle: true } };
  const ui = await opened(t, { world, storage: memory(draftOf(['e_c3', 'confirm', 1])) });
  await ui.rest();
  const evidence = ui.root.querySelector('.rv-evidence');
  const pressed = () => evidence.querySelectorAll('.rv-decide button').filter((button) => button.getAttribute('aria-pressed') === 'true').map((button) => button.dataset.decision);
  assert.deepEqual(pressed(), ['confirm']);
  assert.deepEqual(evidence.querySelectorAll('.rv-decide button').map((button) => button.getAttribute('tabindex')), ['0', '0', '0'], 'reachable by Tab inside the evidence');
  assert.equal(evidence.querySelector('.rv-reverse .rv-revdraft').textContent, S.review.reverseNoDraft);
  await evidence.querySelector('button.rv-d-defer').click();
  assert.deepEqual(pressed(), ['defer']);
  assert.deepEqual(ui.pressed('e_c3'), ['defer'], 'one draft: the row follows');
  await ui.toggle('e_a1', 'confirm').click();
  assert.equal(ui.row('e_c3').querySelector('.rv-revdraft').textContent, S.review.reverseDraft(S.review.decision.confirm));

  // The model changed between two answers of one reading: the evidence shows revision 5, the list row
  // still revision 1. The newer one stands, whichever came first.
  const world2 = model();
  world2.evidenceExtra.e_d4 = { edge: { revision: 5 } };
  const stale = await opened(t, { world: world2, storage: memory(draftOf(['e_d4', 'reject', 1])) });
  assert.equal(stale.text('.rv-tocheck'), S.review.toCheck(1), 'the check of the drafted Edge saw revision 5');
  stale.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  await stale.server.flush();
  assert.equal(stale.row('e_d4').querySelector('.rv-check').textContent, S.review.checkAgain, 'the row of revision 1 does not take the mark back');
  await stale.rest();
  assert.equal(stale.root.querySelector('.rv-evidence .rv-check').textContent, S.review.checkAgain);
  await stale.toggle('e_d4', 'reject').click(); // pressed on the row, which still shows revision 1
  assert.equal(stale.row('e_d4').querySelector('.rv-check').textContent, S.review.checkAgain, 'what was read again is the evidence, not this row');
  await stale.root.querySelector('.rv-evidence button.rv-d-reject').click();
  assert.equal(stale.root.querySelector('.rv-check'), null);
  assert.deepEqual(stored(stale.storage), [{ edgeId: 'e_d4', decision: 'reject', revision: 5, note: '' }]);
});

// --- failures ----------------------------------------------------------------------------------------
test('a list that fails shows an error box with "try again", counts as a failed pane while it is on screen, and is read again with the page', async (t) => {
  const ui = mount(t);
  ui.screen.show();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  await ui.server.fail(ui.server.waiting('/api/find')[0], 'STORE_BUSY');
  const list = ui.root.querySelector('.rv-list');
  const box = list.querySelector('.error');
  assert.equal(box.dataset.code, 'STORE_BUSY');
  assert.equal(box.getAttribute('role'), 'alert');
  assert.equal(list.getAttribute('aria-busy'), 'false');
  assert.deepEqual(ui.page.failures, ['STORE_BUSY'], 'the page is told, so that it reads its status now');
  assert.deepEqual(failedPanes(ui.root, null), [{ code: 'STORE_BUSY', inDetail: false }], 'the page\'s retry-on-recovery rule sees it');
  ui.root.hidden = true;
  assert.deepEqual(failedPanes(ui.root, null), [], 'not while the tab is hidden');
  ui.root.hidden = false;
  ui.screen.sync(); // what the screen does after every answer
  ui.screen.count();
  assert.equal(ui.server.waiting().length, 0, 'a list that failed is not asked for again by the screen itself: no loop');

  const retry = list.querySelector('button.rv-retry');
  assert.equal(retry.textContent, S.retry);
  await retry.click();
  assert.equal(list.querySelector('.error'), null);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);

  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  await ui.server.fail(ui.server.waiting('/api/find')[0], 'NETWORK');
  assert.equal(list.querySelector('.error').dataset.code, 'NETWORK');
  assert.equal(ui.screen.selected, null, 'no row, no selection');
  assert.equal(ui.root.querySelector('#rv-note').disabled, true);
  ui.screen.reload(); // the status came back: the page reads everything again
  await ui.server.flush();
  assert.equal(list.querySelector('.error'), null);
  assert.deepEqual(ui.ids(), ['e_d4']);
});

test('evidence that fails shows an error box with "try again" in the evidence panel', async (t) => {
  const ui = await opened(t);
  ui.timers.run();
  await ui.server.fail(ui.server.waiting('/api/review/edges/')[0], 'GUI_BUSY');
  const evidence = ui.root.querySelector('.rv-evidence');
  assert.equal(evidence.querySelector('.error').dataset.code, 'GUI_BUSY');
  assert.deepEqual(ui.page.failures, ['GUI_BUSY']);
  assert.deepEqual(failedPanes(ui.root, ui.screen.detail.root), [{ code: 'GUI_BUSY', inDetail: true }]);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'the list stays');
  ui.screen.sync();
  ui.screen.resume();
  assert.equal(ui.server.waiting().length, 0, 'not asked again by itself');
  await evidence.querySelector('button.rv-retry').click();
  assert.equal(evidence.querySelector('.error'), null);
  await ui.server.flush();
  assert.match(evidence.textContent, /the whole reason of e_c3/);

  ui.screen.select('e_a1');
  ui.timers.run();
  const [late] = ui.server.waiting('/api/review/edges/');
  ui.screen.select('e_b2');
  await ui.server.fail(late, 'NETWORK');
  assert.equal(evidence.querySelector('.error'), null, 'a failure for a row that is no longer selected shows nothing');
  assert.deepEqual(ui.page.failures, ['GUI_BUSY']);

  ui.screen.select('e_a1');
  ui.timers.run();
  const [replaced] = ui.server.waiting('/api/review/edges/e_a1');
  ui.screen.select('e_b2');
  ui.screen.select('e_a1'); // back on the row before its first request ended
  ui.timers.run();
  await ui.server.fail(replaced, 'ABORTED'); // what api() says of a request a newer one replaced
  assert.equal(evidence.querySelector('.error'), null, 'a replaced request is no failure, even for the row that is selected');
  assert.deepEqual(ui.page.failures, ['GUI_BUSY']);
  await ui.server.flush();
  assert.match(evidence.textContent, /the whole reason of e_a1/);
});

test('the evidence of the rows read last is kept; one read longer ago is read again when its row is selected', async (t) => {
  const world = model();
  world.queue = Array.from({ length: EVIDENCE_KEPT + 1 }, (_, index) => edgeRow(`e_${String(index).padStart(2, '0')}`, REQ_A, HUB1));
  const ui = await opened(t, { world });
  const ids = ui.ids();
  for (const id of ids) {
    ui.screen.select(id);
    await ui.rest();
  }
  const asked = () => ui.server.asked('/api/review/edges/').length;
  assert.equal(asked(), EVIDENCE_KEPT + 1);
  ui.screen.select(ids[1]);
  await ui.rest();
  assert.equal(asked(), EVIDENCE_KEPT + 1, 'kept');
  ui.screen.select(ids[0]);
  await ui.rest();
  assert.equal(asked(), EVIDENCE_KEPT + 2, 'the page holds no more than that many answers');
  assert.match(ui.text('.rv-evidence'), /the whole reason of e_00/);
});

test('lanes that cannot be read show an error box with "try again"; a named lane still lists', async (t) => {
  const ui = mount(t);
  ui.screen.show();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'STORE_BUSY');
  const lanes = ui.root.querySelector('.rv-lanebody');
  assert.equal(lanes.querySelector('.error').dataset.code, 'STORE_BUSY');
  assert.deepEqual(ui.page.failures, ['STORE_BUSY']);
  assert.equal(ui.text('.rv-list'), S.review.noLanes, 'the first lane is not known');
  assert.equal(ui.tab.textContent, 'Review', 'no number is better than a number of before');
  assert.equal(ui.tab.getAttribute('aria-label'), null);
  ui.screen.sync();
  ui.screen.count();
  assert.equal(ui.server.waiting().length, 0, 'lanes that failed are not asked for again by the screen itself');

  ui.nav.hash = '#review/pair/L3-L1/depends_on';
  ui.screen.openRoute(['pair', 'L3-L1', 'depends_on']);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4'], 'a lane the address names needs no summary');
  assert.equal(lanes.querySelector('.error').dataset.code, 'STORE_BUSY');

  await lanes.querySelector('button.rv-retry').click();
  await ui.server.flush();
  assert.equal(lanes.querySelector('.error'), null);
  assert.equal(ui.tab.textContent, 'Review 6');
  assert.equal(lanes.querySelectorAll('button.rv-lane')[1].getAttribute('aria-current'), 'true');

  ui.screen.reload(); // the model changed and its lanes cannot be read: the lanes and the number of before are not shown as if they were of now
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'NETWORK');
  assert.equal(lanes.querySelector('.error').dataset.code, 'NETWORK');
  assert.equal(lanes.querySelector('button.rv-lane'), null);
  assert.equal(ui.tab.textContent, 'Review');
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4']);
  ui.screen.reload(); // the page's recovery: asked again without [Try again]
  await ui.server.flush();
  assert.equal(lanes.querySelector('.error'), null);
  assert.equal(ui.tab.textContent, 'Review 6');
});

test('a pane that failed is asked for once more when the viewer opens the tab again, and only then', async (t) => {
  // The page's return to OK reads only the tab on screen (wiring.mjs failedPanes skips a hidden tab), so a box
  // that failed and was then hidden has nothing else that would read it again.
  const ui = mount(t);
  ui.screen.show();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'STORE_BUSY');
  const lanes = ui.root.querySelector('.rv-lanebody');
  const list = ui.root.querySelector('.rv-list');
  assert.equal(lanes.querySelector('.error').dataset.code, 'STORE_BUSY');
  ui.page.open = false; // the viewer leaves; the status comes back meanwhile, and the hidden boxes are not counted
  ui.root.hidden = true;
  assert.deepEqual(failedPanes(ui.root, null), []);
  await settled();
  assert.equal(ui.server.waiting().length, 0, 'nothing is asked while the tab is closed');
  ui.page.open = true;
  ui.root.hidden = false;
  ui.screen.show();
  assert.deepEqual(ui.server.waiting().map((call) => call.path), ['/api/review/summary'], 'the lanes are asked for again');
  assert.equal(lanes.querySelector('.error'), null);
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  assert.equal(ui.tab.textContent, 'Review 6');

  await ui.server.fail(ui.server.waiting('/api/find')[0], 'RECOVERY_REQUIRED'); // now the list fails
  assert.equal(list.querySelector('.error').dataset.code, 'RECOVERY_REQUIRED');
  ui.page.open = false;
  ui.root.hidden = true;
  ui.page.open = true;
  ui.root.hidden = false;
  ui.screen.show();
  assert.deepEqual(ui.server.waiting().map((call) => call.path), ['/api/find'], 'the list is asked for again, once');
  assert.equal(list.querySelector('.error'), null);
  await ui.server.fail(ui.server.waiting('/api/find')[0], 'RECOVERY_REQUIRED');
  assert.equal(list.querySelector('.error').dataset.code, 'RECOVERY_REQUIRED', 'it failed again: the box is back');
  await settled();
  assert.equal(ui.server.waiting().length, 0, 'and nothing asks in a loop');
  ui.screen.show();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);

  ui.timers.run(); // the evidence of the selected row fails
  await ui.server.fail(ui.server.waiting('/api/review/edges/')[0], 'NETWORK');
  const evidence = ui.root.querySelector('.rv-evidence');
  assert.equal(evidence.querySelector('.error').dataset.code, 'NETWORK');
  ui.screen.show();
  assert.deepEqual(ui.server.waiting().map((call) => call.path), ['/api/review/edges/e_c3'], 'the evidence is asked for again');
  await ui.server.flush();
  assert.match(evidence.textContent, /the whole reason of e_c3/);
  const drawn = evidence.querySelector('.rv-fullreason');
  ui.screen.show();
  await settled();
  assert.equal(ui.server.waiting().length, 0, 'a tab with nothing failed asks for nothing when it is opened again');
  assert.equal(evidence.querySelector('.rv-fullreason'), drawn, 'and evidence that is shown is not drawn anew (what the viewer unfolded in it stays)');
});

// --- reading the model again -------------------------------------------------------------------------
test('when the page reads the model again the number is read at once and the same list keeps its rows and its selection until the answer is here', async (t) => {
  const ui = await opened(t);
  ui.screen.select('e_a1');
  await ui.rest();
  const calls = ui.server.calls.length;
  ui.screen.show();
  await ui.server.flush();
  assert.equal(ui.server.calls.length, calls, 'showing the tab again reads nothing that is there');

  ui.world.queue = ui.world.queue.filter((row) => row.id !== 'e_c3');
  ui.world.lanes[0] = lane('L2', 'L1', 'depends_on', 2, 6, 1);
  ui.screen.show(true); // reloadAll
  assert.deepEqual(ui.server.waiting().map((call) => call.path), ['/api/review/summary', '/api/find']);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2'], 'no flash of an empty list');
  assert.equal(ui.root.querySelector('.rv-list').getAttribute('aria-busy'), 'true');
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_a1', 'e_b2']);
  assert.equal(ui.screen.selected, 'e_a1', 'the row that was selected still is');
  assert.equal(ui.tab.textContent, 'Review 5');
  assert.equal(ui.root.querySelector('button.rv-lane .rv-laneleft').textContent, S.review.left(2));
  await ui.rest();
  assert.equal(ui.server.asked('/api/review/edges/e_a1').length, 2, 'its evidence is read again: it is of the model before');

  ui.page.open = false;
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(ui.server.calls.slice(-1).map((call) => call.path), ['/api/review/summary'], 'a hidden tab reads its number only');
  ui.page.open = true;
  ui.screen.show();
  assert.deepEqual(ui.server.waiting().map((call) => call.path), ['/api/find'], 'and its list when it is shown');
  await ui.server.flush();

  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  await ui.server.flush();
  ui.page.open = false;
  ui.screen.reload();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'NETWORK');
  assert.equal(ui.server.waiting().length, 0, 'nor does a number that cannot be read make a hidden tab read its list');
  assert.deepEqual(ui.page.failures, ['NETWORK'], 'the page is told all the same');
});

test('when the first lane is finished after a reload, a bare #review opens the lane that is first now', async (t) => {
  const ui = await opened(t);
  ui.world.queue = ui.world.queue.slice(3);
  ui.world.lanes[0] = lane('L2', 'L1', 'depends_on', 0, 8, 1);
  ui.screen.reload();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4']);
  assert.equal(ui.server.asked('/api/find').at(-1).params.pair, 'L3-L1');
  assert.equal(ui.nav.hash, '#review');
  assert.equal(ui.root.querySelectorAll('button.rv-lane').find((button) => button.getAttribute('aria-current') === 'true').dataset.lane, 'L3-L1-depends_on');

  ui.world.queue = [];
  ui.world.lanes = ui.world.lanes.map((item) => lane(item.from, item.to, item.type, 0, item.confirmed + item.suggested, item.rejected));
  ui.screen.reload();
  await ui.server.flush();
  assert.equal(ui.text('.rv-list'), S.review.empty.top, 'nothing left: nothing is asked for');
  assert.equal(ui.tab.textContent, 'Review 0');
  assert.equal(ui.server.waiting().length, 0);
});

// --- the contract with the server (review-contract.json) ---------------------------------------------
test('what the page knows by heart is what the contract lists: the page size, the Edge types, the views, words for every "why" code', () => {
  const { values } = CONTRACT;
  assert.equal(PAGE, values.page, 'a page of the list is the most the server gives');
  assert.deepEqual([...EDGE_TYPES].sort(), [...values.edgeTypes].sort(), 'a lane of a type the page does not know could not be named in the address');
  for (const view of SIDE_VIEWS) assert.ok(values.views.includes(view), view);
  for (const view of values.views) assert.ok(Array.isArray(toggles(view, 'suggested')), view);
  for (const [language, strings] of [['en', S], ['ko', KO]]) {
    for (const code of values.why) {
      const said = ['lane', 'hub', 'row'].flatMap((level) => whyWords({ why: [code], gain: 2, hubGain: 3 }, level, strings));
      assert.ok(said.length === 1 && typeof said[0] === 'string' && said[0] && said[0] !== code, `${language}: ${code} is said in words, once`);
    }
    for (const reason of values.prepareBlocked) assert.ok(strings.review.blocked[reason], `${language}: ${reason} is said in words`);
  }
});

test('every sample of the contract is drawn as it stands: each case a field can be in, with nothing read that no sample has', async (t) => {
  const page = sample('find', 'a page of the queue');
  const cases = Object.keys(CONTRACT.routes.edge.samples);
  for (const [at, name] of Object.keys(CONTRACT.routes.summary.samples).entries()) {
    const summary = sample('summary', name);
    const evidence = sample('edge', cases[at % cases.length]);
    const world = model();
    world.said = (call) => ({ summary: () => summary, edge: () => evidence,
      find: () => (call.params.view === 'queue' ? page : sample('find', 'a view with no rows')) })[routeOf(call.path)]();
    const ui = await opened(t, { world });
    assert.equal(ui.tab.textContent, `Review ${summary.result.total}`, name);
    assert.deepEqual(ui.root.querySelectorAll('button.rv-lane').map((button) => button.dataset.lane).filter(Boolean).sort(), summary.result.lanes.map((item) => item.id).sort(), name);
    assert.deepEqual(ui.ids(), page.result.items.map((row) => row.id), 'the rows, in the order they came');
    for (const said of summary.result.lanes) {
      const button = ui.root.querySelectorAll('button.rv-lane').find((item) => item.dataset.lane === said.id);
      assert.equal(button.querySelector('.rv-laneleft').textContent, S.review.left(said.remaining), `${name}: ${said.id} shows what is left of it`);
      assert.equal(button.querySelector('.rv-bar > i').style.getPropertyValue('width'), `${Math.round(said.progress * 100)}%`, `${name}: ${said.id} shows the server's progress`);
      assert.equal(Boolean(button.closest('#rv-fold-done')), !(said.remaining > 0), `${name}: ${said.id} is finished when nothing is left of it`);
    }
    const box = ui.root.querySelector('.rv-blocked');
    assert.equal(box.hidden, summary.result.canPrepare, name);
    const blocked = summary.result.prepareBlocked;
    if (blocked) assert.equal(box.textContent.includes(blocked.reason), false, `${name}: said in words, not as the code`);
    if (blocked && blocked.reason === 'confirmed_cycle') for (const name of [...blocked.nodeKeys, ...blocked.edgeIds]) assert.ok(box.textContent.includes(name), name);

    const said = evidence.result;
    ui.screen.select(said.edge.id, { now: true });
    await ui.rest();
    const panel = ui.root.querySelector('.rv-evidence');
    assert.equal(panel.querySelector('.error'), null, cases[at % cases.length]);
    assert.equal(panel.querySelector('.rv-fullreason').textContent, said.edge.reason);
    assert.deepEqual(panel.querySelectorAll('.rv-nodecard .summary').map((item) => item.textContent), [said.edge.from.summary, said.edge.to.summary].filter(Boolean));
    const facts = panel.querySelectorAll('dl.facts dt').map((dt) => dt.textContent);
    if (!said.changeSet) assert.deepEqual(facts, [], 'no ChangeSet: no facts of one');
    else assert.deepEqual(facts, ['ChangeSet', ...(said.changeSet.summary ? [S.review.changeSummary] : []), said.changeSet.appliedAt ? S.review.applied : S.review.created, S.review.operation]);
    assert.deepEqual(panel.querySelectorAll('.rv-sections .rv-unit').map((unit) => unit.textContent), said.evidence.sections.flatMap((section) => section.units));
    assert.equal(Boolean(panel.querySelector('.rv-everror')), Boolean(said.evidence.error));
    assert.deepEqual(ui.page.failures, [], name);
    ui.dom.remove();
  }
});

test('the stand-in server holds itself and the page to the contract: a field, a type or an argument the samples do not have is a fault', async (t) => {
  for (const [name, route] of Object.entries(CONTRACT.routes)) {
    for (const [title, said] of Object.entries(route.samples)) assert.deepEqual(answerFaults(name, said), [], title);
  }
  const page = sample('find', 'a page of the queue');
  const row = page.result.items[0];
  const withRow = (changed) => like(page, { result: like(page.result, { items: [changed] }) });
  assert.deepEqual(answerFaults('find', withRow(like(row, { rank: 1 }))), ['result.items[].rank is in no sample']);
  assert.deepEqual(answerFaults('find', withRow(like(row, { gain: '3' }))), ['result.items[].gain is string; the samples have number']);
  assert.deepEqual(answerFaults('find', withRow(like(row, { reason: null }))), ['result.items[].reason is null; the samples have string']);
  const { hubRows, ...short } = row;
  assert.deepEqual(answerFaults('find', withRow(short)), ['result.items[] lacks "hubRows", which every sample has']);
  assert.deepEqual(answerFaults('edge', like(EVIDENCE, { gui: like(EVIDENCE.gui, { cli: { history: 'inspan log' } }) })), [], 'a field only some samples have may be absent');
  assert.deepEqual(answerFaults('edge', like(EVIDENCE, { result: like(EVIDENCE.result, { edge: like(EVIDENCE.result.edge, { from: like(EVIDENCE.result.edge.from, { content: { any: [1, { thing: null }] } }) }) }) })), [],
    'the content of a Node is the project\'s own');

  const faults = [];
  const read = strict('find', page, (fault) => faults.push(fault));
  assert.equal(read.result.items[0].from.key, 'PRD-001');
  assert.deepEqual(read.result.items.map((item) => item.reverse && item.reverse.id), [null, 'e_intake_screen'], 'what is there reads as it is');
  assert.equal(read.result.items[1], read.result.items[1], 'and the same thing is the same thing each time it is read');
  assert.throws(() => read.result.items[0].rank, /the page read result\.items\[\]\.rank of \/api\/find/);
  assert.throws(() => read.result.items[1].reverse.reason, /result\.items\[\]\.reverse\.reason/);
  assert.throws(() => 'pages' in read.result, /result\.pages/);
  assert.equal(faults.length, 3, 'and each such read is kept for the end of the test');
  const lone = strict('edge', sample('edge', 'an Edge that no ChangeSet created, on a server without a ledger'));
  assert.equal(lone.gui.cli.changeSet, undefined, 'a field that another sample has reads as absent here');
  assert.equal(lone.result.edge.from.content.anything, undefined, 'the content of a Node is read freely');
  assert.equal(JSON.parse(JSON.stringify(read)).result.total, page.result.total);

  assert.deepEqual(requestFaults('/api/find', listParams({ kind: 'top' }, SUMMARY.result.lanes)), []);
  assert.deepEqual(requestFaults('/api/find', { kind: 'suggested_edges', sort: 'gain' }), ['/api/find does not take "sort"']);
  // `reach` is taken from P3 on, alone and in its form (lens-contract.json `values.reachArgument`).
  assert.deepEqual(CONTRACT.routes.find.arguments, { accepted: ['kind', 'view', 'pair', 'type', 'node', 'limit', 'offset', 'reach'], refused: [], alone: { reach: LENS.values.reachArgument.alone } });
  assert.deepEqual(requestFaults('/api/find', { kind: 'suggested_edges', reach: 'down.n_abc.n_def' }), []);
  assert.deepEqual(requestFaults('/api/find', { kind: 'suggested_edges', reach: 'n_abc' }), ['reach=n_abc is not {dir}.{target}.{node}'], 'a reach of another form');
  assert.deepEqual(requestFaults('/api/find', { kind: 'suggested_edges', reach: 'down.n_abc.n_def', pair: 'L2-L1', node: 'n_abc' }),
    ['reach is given alone: not with "pair"', 'reach is given alone: not with "node"']);
  assert.deepEqual(requestFaults('/api/find', { kind: 'suggested_edges', view: 'all', limit: PAGE + 1 }), ['view=all is not one of queue, deferred, batched, rejected', `limit=${PAGE + 1} is not 0..${PAGE}`]);
  assert.deepEqual(requestFaults('/api/find', { view: 'queue' }), ['/api/find needs "kind"']);
  assert.deepEqual(requestFaults('/api/review/edges/e_abc'), []);
  assert.deepEqual(requestFaults('/api/review/lanes'), ['/api/review/lanes is no route of review-contract.json']);

  // On the stand-in server of every test here: what it answers and what the page asks is checked as it happens.
  const world = model();
  world.said = (call) => (routeOf(call.path) === 'summary' ? like(SUMMARY, { result: like(SUMMARY.result, { lanesLeft: 3 }) }) : pageOf(world, call.params));
  const ui = await opened(t, { world });
  assert.deepEqual(ui.server.faults.splice(0), ['the stand-in server\'s answer to /api/review/summary: result.lanesLeft is in no sample']);
  ui.server.request('/api/find', { params: { kind: 'suggested_edges', sort: 'gain' } });
  assert.deepEqual(ui.server.faults.splice(0), ['/api/find does not take "sort"']);
});

// --- the keyboard never ends on the page body --------------------------------------------------------
function goneWorld() {
  const world = model();
  world.others = ['e_x7', 'e_x8', 'e_x9'].map((id) => edgeRow(id, FLOW_E, HUB2, { status: 'confirmed' })); // decided elsewhere since
  return { world, storage: memory(draftOf(['e_x7', 'confirm'], ['e_x8', 'reject'], ['e_x9', 'confirm'])) };
}

test('[Remove] pressed from the keyboard hands it to the entry that takes its place, and to the selected row when none is left', async (t) => {
  const ui = await opened(t, goneWorld());
  const removes = () => ui.root.querySelectorAll('.rv-gone button.rv-remove');
  const left = () => ui.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent);
  assert.deepEqual(left(), ['e_x7', 'e_x8', 'e_x9']);
  removes()[1].focus();
  await removes()[1].click();
  assert.deepEqual(left(), ['e_x7', 'e_x9']);
  assert.ok(focusOn(removes()[1]), 'the entry that took the place of the removed one');
  await removes()[1].click();
  assert.ok(focusOn(removes()[0]), 'the last of the list was removed: the one before it');
  await removes()[0].click();
  assert.equal(ui.root.querySelector('.rv-gone').hidden, true);
  assert.ok(focusOn(ui.row('e_c3').querySelector('button.rv-open')), 'none is left: the selected row');

  // Without a row (nothing left in the queue) the list itself takes it.
  const bare = goneWorld();
  bare.world.queue = [];
  bare.world.lanes = [];
  const empty = await opened(t, bare);
  const last = () => empty.root.querySelectorAll('.rv-gone button.rv-remove');
  assert.equal(last().length, 3, 'a queue with no row left still compares the drafted Edges with the model');
  for (let count = 3; count > 0; count -= 1) {
    last()[0].focus();
    await last()[0].click();
  }
  assert.ok(focusOn(empty.root.querySelector('.rv-list')));

  // The keyboard is not pulled from another place: a click of the mouse leaves the focus where it was.
  const other = await opened(t, goneWorld());
  const toggle = other.toggle('e_c3', 'defer');
  toggle.focus();
  await other.root.querySelector('.rv-gone button').click();
  assert.ok(focusOn(toggle));
});

test('[Try again] hands the keyboard to the pane it stands in before it goes with its error box', async (t) => {
  const ui = mount(t);
  ui.screen.show();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'INTERNAL_ERROR');
  const lanes = ui.root.querySelector('.rv-lanebody');
  const again = lanes.querySelector('.rv-retry');
  again.focus();
  await again.click();
  assert.ok(focusOn(lanes), 'the lanes box while the lanes are read');
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  const current = ui.root.querySelectorAll('button.rv-lane').find((button) => button.getAttribute('aria-current') === 'true');
  assert.ok(focusOn(current), 'the lanes are here: the lane shown has the keyboard, and the arrow keys walk from it');

  const list = ui.root.querySelector('.rv-list');
  await ui.server.fail(ui.server.waiting('/api/find')[0], 'INTERNAL_ERROR');
  const retry = list.querySelector('.rv-retry');
  retry.focus();
  await retry.click();
  assert.ok(focusOn(list), 'the list while its rows are read');
  await ui.server.answer(ui.server.waiting('/api/find')[0]);
  assert.ok(focusOn(list));
  assert.equal(ui.rows().length, 3);

  const evidence = ui.root.querySelector('.rv-evidence');
  ui.timers.run();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/edges/')[0], 'INTERNAL_ERROR');
  const third = evidence.querySelector('.rv-retry');
  third.focus();
  await third.click();
  assert.ok(focusOn(evidence), 'the evidence panel while the evidence is read');
  await ui.server.flush();
  assert.ok(focusOn(evidence));
  assert.match(evidence.textContent, /the whole reason of e_c3/);

  // Pressed with the mouse while the keyboard is elsewhere, nothing is moved.
  const other = mount(t);
  other.screen.show();
  await settled();
  await other.server.answer(other.server.waiting('/api/review/summary')[0]);
  await other.server.fail(other.server.waiting('/api/find')[0], 'INTERNAL_ERROR');
  const lane = other.root.querySelector('button.rv-lane');
  lane.focus();
  await other.root.querySelector('.rv-list .rv-retry').click();
  assert.ok(focusOn(lane));
});

test('picking a lane hands the keyboard to the list when the lanes are no longer shown, or when the pressed button went with the choice', async (t) => {
  const ui = await opened(t);
  const list = ui.root.querySelector('.rv-list');
  const [first, second] = ui.root.querySelectorAll('button.rv-lane');
  second.focus();
  await second.click();
  await ui.server.flush();
  assert.ok(focusOn(second), 'a wide window shows the lanes beside the list: the keyboard stays on the lane, for the next arrow key');

  ui.page.narrow = true; // one column at a time: the list takes the place of the lanes
  first.focus();
  await first.click();
  assert.equal(ui.root.dataset.pane, 'list');
  assert.ok(focusOn(list));
  await ui.server.flush();
  assert.ok(focusOn(list));

  ui.page.narrow = false;
  ui.screen.pick({ kind: 'node', node: 'n_hub1' });
  await ui.server.flush();
  const whole = ui.root.querySelector('.rv-listhead button'); // "First lane of the queue": it stands in the head that names the Node
  whole.focus();
  await whole.click();
  assert.equal(ui.root.querySelector('.rv-listhead button'), null);
  assert.ok(focusOn(list), 'the button went with the head it stood in');

  // A pick that no control of the page made (the keyboard is nowhere) moves nothing.
  globalThis.document.activeElement = globalThis.document.body;
  ui.page.narrow = true;
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  assert.ok(focusOn(globalThis.document.body));
});

test('a row opened from the keyboard, or where the evidence takes the place of the list, takes the keyboard to the evidence, and Esc brings it back', async (t) => {
  const ui = await opened(t);
  const open = ui.row('e_a1').querySelector('button.rv-open');
  const evidence = ui.root.querySelector('.rv-evidence');
  open.focus();
  await open.fire('click', { detail: 1 }); // the mouse, in a wide window: the row stays where the keyboard is
  assert.deepEqual([ui.screen.selected, ui.root.dataset.pane, focusOn(open)], ['e_a1', 'evidence', true]);
  await open.fire('click', { detail: 0 }); // Space on the button: a click that no pointer made
  assert.ok(focusOn(evidence), 'as with Enter');
  await evidence.fire('keydown', { key: 'Escape' });
  assert.ok(focusOn(open));

  ui.page.narrow = true;
  const other = ui.row('e_b2').querySelector('button.rv-open');
  other.focus();
  await other.fire('click', { detail: 1 }); // a tap: the list is not shown beside the evidence
  assert.deepEqual([ui.screen.selected, ui.root.dataset.pane, focusOn(evidence)], ['e_b2', 'evidence', true]);
  await evidence.fire('keydown', { key: 'Escape' });
  assert.deepEqual([ui.root.dataset.pane, focusOn(other)], ['list', true]);

  // [Back to the list] with no row to go back to: the list itself.
  const world = model();
  world.queue = [];
  world.lanes = [];
  const empty = await opened(t, { world });
  empty.screen.setPane('evidence');
  const back = empty.root.querySelector('.rv-back');
  back.focus();
  await back.click();
  assert.deepEqual([empty.root.dataset.pane, focusOn(empty.root.querySelector('.rv-list'))], ['list', true]);
});

// --- the draft, further ------------------------------------------------------------------------------
// A storage with room for `room` characters of one value: what a browser does when the address is over its quota.
function limited(initial = {}) {
  const storage = memory(initial);
  const set = storage.setItem;
  storage.room = Infinity;
  storage.setItem = (key, value) => {
    if (String(value).length > storage.room) throw new Error('QuotaExceededError');
    set(key, value);
  };
  return storage;
}

test('a write the browser refuses takes the stored draft away: no older draft comes back with the next page load, and the notice says what is true', async (t) => {
  const draft = new Map([['e_a1', { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }]]);
  const full = limited(draftOf(['e_c3', 'confirm']));
  full.room = 0;
  assert.equal(draftWrite(full, KEY, draft), false);
  assert.equal(full.data.has(KEY), false, 'the copy of before is removed');
  assert.equal(draftStale(full, KEY), false);
  const stuck = memory(draftOf(['e_c3', 'confirm']));
  Object.assign(stuck, { setItem: refuses, removeItem: refuses });
  assert.equal(draftWrite(stuck, KEY, draft), false);
  assert.equal(draftStale(stuck, KEY), true, 'a copy that cannot be removed is still there');
  assert.equal(draftStale({ getItem: refuses }, KEY), false, 'a storage that cannot be read gives no draft at the next load either');
  assert.equal(draftStale(null, KEY), false);

  const storage = limited();
  const ui = await opened(t, { storage });
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_a1', 'confirm').click();
  assert.equal(stored(storage).length, 2);
  storage.room = 0; // another page of this address filled the storage
  await ui.toggle('e_b2', 'defer').click();
  await ui.toggle('e_a1', 'reject').click();
  const notice = ui.root.querySelector('.rv-notice');
  assert.deepEqual([ui.pressed('e_c3'), ui.pressed('e_a1'), ui.pressed('e_b2')], [['confirm'], ['reject'], ['defer']], 'the page keeps its decisions');
  assert.equal(notice.textContent, S.review.draftUnsaved(3));
  assert.ok(notice.classList.contains('unsaved'));
  assert.equal(storage.data.has(KEY), false);
  const next = await opened(t, { storage }); // the next page load
  assert.deepEqual(['e_c3', 'e_a1', 'e_b2'].map((id) => next.pressed(id)), [[], [], []], 'lost, as the notice said: not the two confirms of before');
  assert.equal(next.root.querySelector('.rv-notice').hidden, true);

  storage.room = Infinity; // room again: the next decision stores the whole draft
  await ui.toggle('e_c3', 'reject').click();
  assert.deepEqual(stored(storage).map((entry) => [entry.edgeId, entry.decision]), [['e_c3', 'reject'], ['e_a1', 'reject'], ['e_b2', 'defer']]);
  assert.equal(notice.textContent, S.review.draftNotice(3, '8871'));
  assert.ok(!notice.classList.contains('unsaved'));

  // The stored copy cannot be taken away either: it will come back, and the notice says that instead.
  const kept = memory(draftOf(['e_c3', 'confirm']));
  const late = await opened(t, { storage: kept });
  Object.assign(kept, { setItem: refuses, removeItem: refuses });
  await late.toggle('e_a1', 'confirm').click();
  assert.equal(late.text('.rv-notice'), S.review.draftStale(2));
  assert.ok(late.root.querySelector('.rv-notice').classList.contains('unsaved'));
  for (const strings of [S, KO]) assert.notEqual(strings.review.draftStale(2), strings.review.draftUnsaved(2));
});

test('the notice and the counts speak of the same decisions: those of Edges that left the queue are listed apart', async (t) => {
  const ui = await opened(t, goneWorld());
  const notice = ui.root.querySelector('.rv-notice');
  assert.equal(notice.hidden, true, 'no decision stands, so none is "unsent"');
  assert.equal(ui.text('.rv-counts'), S.review.draftOnlyGone, 'not "No decision yet": three are listed right below');
  assert.equal(ui.root.querySelector('.rv-gone strong').textContent, S.review.gone(3));
  await ui.toggle('e_c3', 'confirm').click();
  assert.equal(notice.textContent, S.review.draftNotice(1, '8871'));
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 0', 'Defer 0']);
  await ui.root.querySelector('.rv-clearbtn').click();
  assert.equal(ui.text('.rv-clearask'), S.review.clearAsk(4), '[Clear draft] drops all that is stored, and says how many');
  await ui.toggle('e_c3', 'confirm').click();
  for (let count = 3; count > 0; count -= 1) await ui.root.querySelector('.rv-gone button').click();
  assert.equal(ui.text('.rv-counts'), S.review.draftNone);
  for (const strings of [S, KO]) assert.notEqual(strings.review.draftOnlyGone, strings.review.draftNone);
});

test('while the list is read again a press on the pressed decision takes it back, as the button shows', async (t) => {
  const ui = await opened(t);
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_a1', 'reject').click();
  ui.screen.reload(); // "model changed": the rows of the reading before stay until the answer is here
  await settled();
  assert.deepEqual(ui.pressed('e_c3'), ['confirm']);
  await ui.toggle('e_c3', 'confirm').click();
  assert.deepEqual(ui.pressed('e_c3'), [], 'one press');
  assert.deepEqual(stored(ui.storage).map((entry) => entry.edgeId), ['e_a1']);
  await ui.server.flush();
  assert.deepEqual([ui.pressed('e_c3'), ui.pressed('e_a1')], [[], ['reject']], 'and it stays so when the answer is here');
});

test('a decision made on a row while the list is read again is checked like the others when the new list no longer shows its Edge', async (t) => {
  const ui = await opened(t);
  const moved = ui.world.queue.find((row) => row.id === 'e_b2'); // confirmed elsewhere since: out of the queue
  ui.world.queue = ui.world.queue.filter((row) => row !== moved);
  ui.world.others = [{ ...moved, status: 'confirmed', revision: 2 }];
  ui.screen.reload();
  await settled();
  await ui.toggle('e_b2', 'confirm').click(); // its row of the reading before is still there to press
  assert.deepEqual([ui.pressed('e_b2'), stored(ui.storage).map((entry) => entry.edgeId)], [['confirm'], ['e_b2']]);
  await ui.server.flush();
  assert.deepEqual(ui.ids().includes('e_b2'), false);
  assert.equal(ui.server.asked('/api/review/edges/e_b2').length, 1, 'nothing of this reading says how the Edge is now: the page asks');
  assert.deepEqual(linesOf(trayOf(ui).gone).map((item) => [item.dataset.edge, item.querySelector('.key').textContent]), [['e_b2', 'PRD-003 → BIZ-002']],
    'and lists the decision apart, as one whose Edge left the queue, by the keys of its two Nodes');
  assert.equal(ui.root.querySelector('.rv-notice').hidden, true, 'no decision stands');
});

test('a decision whose Edge moved to another list does not mark the row the Edge has there', async (t) => {
  // "Reopen" was drafted on e_c3 while it was rejected; it is suggested again (set back elsewhere) and stands in the queue.
  const ui = await opened(t, { storage: memory(draftOf(['e_c3', 'reopen'], ['e_a1', 'confirm'], ['e_r1', 'confirm'])) });
  assert.deepEqual(ui.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent), ['e_c3', 'e_r1'], 'the tray lists them apart');
  assert.deepEqual([ui.row('e_c3').dataset.decision, ui.pressed('e_c3')], ['', []], 'no coloured bar on a row none of whose buttons is pressed');
  assert.deepEqual([ui.row('e_a1').dataset.decision, ui.pressed('e_a1')], ['confirm', ['confirm']], 'a decision that stands marks its row');
  // The mirror: "confirm" drafted on an Edge that was rejected elsewhere, seen in the list of the rejected.
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  await ui.server.flush();
  assert.deepEqual([ui.row('e_r1').dataset.decision, ui.pressed('e_r1')], ['', []]);
  await ui.toggle('e_r1', 'reopen').click(); // decided here, in the list it stands in now
  assert.deepEqual([ui.row('e_r1').dataset.decision, ui.pressed('e_r1')], ['reopen', ['reopen']]);
});

// --- the page around the screen ----------------------------------------------------------------------
test('a number that failed behind another tab is asked for again when the page says so, and only then', async (t) => {
  const ui = mount(t);
  ui.page.open = false; // another tab is the open one
  ui.screen.recount();
  await settled();
  assert.equal(ui.server.asked('/api/review/summary').length, 0, 'only a number that failed: one nobody asked for yet waits until the page asks (after its first map)');
  ui.screen.count();
  await settled();
  assert.equal(ui.screen.countFailure, null);
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'NETWORK');
  assert.equal(ui.screen.countFailure, 'NETWORK', 'the page learns why: only a failure that passes is worth a retry by itself');
  assert.equal(ui.tab.textContent, 'Review');
  ui.screen.count();
  await settled();
  assert.equal(ui.server.asked('/api/review/summary').length, 1, 'count() does not ask twice in one reading');
  ui.screen.recount();
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/review/summary').length, 2);
  assert.deepEqual([ui.tab.textContent, ui.screen.countFailure], ['Review 6', null]);
  ui.screen.recount();
  await settled();
  assert.equal(ui.server.asked('/api/review/summary').length, 2, 'nothing failed: nothing is asked');
  assert.equal(ui.server.asked('/api/find').length, 0, 'the list of a tab that is not open is not read');
});

test('the first list is told to the page: when its answer or its failure is here, and when none will be asked for', async (t) => {
  const told = async (screen) => {
    let done = false;
    screen.listed.then(() => { done = true; });
    await settled();
    return done;
  };
  const ui = mount(t); // the bare #review: the first lane is known only with the summary
  ui.screen.show();
  await settled();
  assert.equal(await told(ui.screen), false);
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  assert.equal(await told(ui.screen), false, 'the summary is not the list');
  await ui.server.answer(ui.server.waiting('/api/find')[0]);
  assert.equal(await told(ui.screen), true);

  const failing = mount(t, { hash: '#review/pair/L2-L1/depends_on' });
  failing.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  await settled();
  await failing.server.fail(failing.server.waiting('/api/find')[0], 'ABORTED');
  assert.equal(await told(failing.screen), false, 'a request that gave way to a newer one is no answer');
  failing.screen.reload();
  await settled();
  await failing.server.fail(failing.server.waiting('/api/find')[0], 'INTERNAL_ERROR');
  assert.equal(await told(failing.screen), true, 'a failure is: the error box is what the tab shows first');

  const world = model();
  world.queue = [];
  world.lanes = [];
  const empty = mount(t, { world });
  empty.screen.show();
  await settled();
  await empty.server.answer(empty.server.waiting('/api/review/summary')[0]);
  assert.deepEqual([empty.server.asked('/api/find').length, await told(empty.screen)], [0, true], 'an empty queue asks for no list');

  const blind = mount(t);
  blind.screen.show();
  await settled();
  await blind.server.fail(blind.server.waiting('/api/review/summary')[0], 'INTERNAL_ERROR');
  assert.deepEqual([blind.server.asked('/api/find').length, await told(blind.screen)], [0, true], 'no summary, no first lane, no list');

  // The viewer left the tab before its list was asked for: what waits for the list is not held back by a closed tab.
  for (const fails of [false, true]) {
    const left = mount(t);
    left.screen.show();
    await settled();
    left.page.open = false;
    const summary = left.server.waiting('/api/review/summary')[0];
    await (fails ? left.server.fail(summary, 'INTERNAL_ERROR') : left.server.answer(summary));
    assert.deepEqual([left.server.asked('/api/find').length, await told(left.screen)], [0, true], fails ? 'the summary failed' : 'the summary came');
  }
});

test('the words say what they are for: a pair drafted into a cycle reads differently from one that could be, and one decision is not "all" of them', () => {
  for (const strings of [S, KO]) assert.notEqual(strings.review.cycleBoth, strings.review.cycleNote);
  assert.doesNotMatch(KO.review.clearAsk(1), /모두/);
  assert.match(KO.review.clearAsk(2), /2개를 모두/);
  assert.doesNotMatch(S.review.clearAsk(1), /all/);
  // Two texts of the tab that are the same in one language are the same in the other: a difference only one language makes is lost.
  const leaves = (words, path = '') => Object.entries(words).flatMap(([key, value]) => (typeof value === 'string' ? [[`${path}${key}`, value]]
    : value && typeof value === 'object' ? leaves(value, `${path}${key}.`) : []));
  for (const [here, there] of [[KO, S], [S, KO]]) {
    const other = new Map(leaves(there.review));
    const seen = new Map();
    for (const [key, text] of leaves(here.review)) {
      if (seen.has(text)) assert.equal(other.get(key), other.get(seen.get(text)), `${seen.get(text)} and ${key} read the same in one language only`);
      else seen.set(text, key);
    }
  }
});

// --- rules that no test held before -------------------------------------------------------------------
test('a lane shows what is left of it, which is not what is suggested in it, and the progress the server gave', async (t) => {
  const ui = await opened(t);
  const body = ui.root.querySelector('.rv-lanebody');
  const laneOf = (id) => body.querySelectorAll('button.rv-lane').find((button) => button.dataset.lane === id);
  const part = laneOf('L3-L1-depends_on'); // 4 suggested, 1 left
  assert.equal(part.querySelector('.rv-laneleft').textContent, S.review.left(1), 'what is left, not the 4 that are suggested');
  assert.equal(part.getAttribute('aria-label'), S.review.laneLabel('L3', 'L1 Business', 'depends_on', 1, 45), 'said the same way');
  assert.equal(part.getAttribute('title'), S.review.laneTitle(4, 1, 0), 'the counts by status are in the tooltip');
  assert.equal(part.querySelector('.rv-bar > i').style.getPropertyValue('width'), '45%', 'the server\'s number, not one worked out here from the counts');
  assert.equal(part.querySelector('.rv-lanepct').textContent, '45%');
  assert.deepEqual([part.classList.contains('done'), Boolean(part.closest('.rv-foldbody'))], [false, false], 'among the lanes with rows left');
  const none = laneOf('L1-L0-depends_on'); // 2 suggested, none left
  assert.deepEqual([none.classList.contains('done'), Boolean(none.closest('#rv-fold-done'))], [true, true], 'nothing left: a finished lane, although two of its Edges are still suggested');
  assert.equal(none.querySelector('.rv-laneleft').textContent, S.review.left(0));
  assert.equal(none.getAttribute('aria-label'), S.review.laneLabel('L1 Business', 'L0', 'depends_on', 0, 67));
  assert.match(body.querySelectorAll('button.rv-fold')[1].textContent, new RegExp(`${S.review.done(1)}$`));

  // The lane's place in the queue stands by the head of its list; a finished lane says that nothing is left.
  assert.equal(ui.text('.rv-listhead .rv-place'), S.review.head.place(1));
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  await ui.server.flush();
  assert.equal(ui.text('.rv-listhead .rv-place'), S.review.head.place(2));
  ui.screen.pick({ kind: 'lane', pair: 'L1-L0', type: 'depends_on' });
  await ui.server.flush();
  assert.equal(ui.text('.rv-listhead .rv-place'), S.review.head.finished);

  // The related_to fold counts what is left in its lanes.
  const world = model();
  world.lanes[3] = lane('L3', 'L2', 'related_to', 2, 0, 0, { remaining: 1 });
  const other = await opened(t, { world });
  assert.match(other.root.querySelector('button.rv-fold').textContent, new RegExp(`${S.review.related(1, 1)}$`));
});

test('a decision, a decision key, a keystroke in the note and [Clear draft] ask the server nothing', async (t) => {
  const ui = await opened(t);
  await ui.rest(); // the evidence of the selected row is here
  const asked = ui.server.calls.length;
  const list = ui.root.querySelector('.rv-list');
  const field = ui.root.querySelector('#rv-note');
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_c3', 'reject').click();
  await list.fire('keydown', { key: 'd', target: ui.row('e_c3').querySelector('button.rv-open') });
  await ui.root.querySelector('.rv-evidence').fire('keydown', { key: 'c' });
  const count = ui.root.querySelector('.rv-count');
  const clearButton = ui.root.querySelector('.rv-clearbtn');
  for (const text of ['s', 'se', 'see']) {
    field.value = text;
    await field.fire('input');
  }
  assert.equal(ui.text('.rv-notecount'), S.review.noteCount(3, NOTE_MAX));
  assert.ok(ui.root.querySelector('.rv-count') === count && ui.root.querySelector('.rv-clearbtn') === clearButton, 'a keystroke rewrites the counter of the note, not the tray');
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_c3', 'confirm').click();
  ui.timers.run();
  await settled();
  assert.equal(ui.server.calls.length, asked, 'the draft is the browser\'s own: nothing of it is sent or read');
  await ui.toggle('e_a1', 'defer').click(); // a decision on another row selects it: its evidence, and nothing else
  ui.timers.run();
  await settled();
  assert.deepEqual(ui.server.calls.slice(asked).map((call) => call.path), ['/api/review/edges/e_a1']);
  await ui.server.flush();
  await ui.root.querySelector('.rv-clearbtn').click();
  await ui.root.querySelector('.rv-clearyes').click();
  await settled();
  assert.equal(ui.server.calls.length, asked + 1);
});

test('the browser\'s own parts: the draft in localStorage, the address in the history, a timer that fires, the storage event, the width of the window', async (t) => {
  const names = ['window', 'location', 'history', 'matchMedia'];
  const before = names.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  t.after(() => { for (const [name, was] of before) { if (was) Object.defineProperty(globalThis, name, was); else delete globalThis[name]; } });
  const set = (name, value) => Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
  const local = memory();
  const heard = [];
  set('window', { localStorage: local, sessionStorage: memory(), addEventListener: (type, listener) => heard.push([type, listener]) });
  assert.ok(browserStorage() === local, 'the draft has to outlive the tab: localStorage, not sessionStorage');
  set('window', { get localStorage() { return refuses(); } });
  assert.equal(browserStorage(), null, 'a browser that refuses even the look at its storage');

  const calls = [];
  set('location', { hash: '#review', port: '8871', host: '127.0.0.1:8871', hostname: '127.0.0.1' });
  set('history', { pushState: (_state, _title, hash) => { calls.push(['push', hash]); globalThis.location.hash = hash; },
    replaceState: (_state, _title, hash) => { calls.push(['replace', hash]); globalThis.location.hash = hash; } });
  const nav = browserAddress();
  assert.deepEqual([nav.read(), nav.port()], ['#review', '8871'], 'the notice names the port, which is what --port takes');
  nav.push('#review');
  assert.deepEqual(calls, [], 'the address already shown adds no entry to the history');
  nav.push('#review/view/rejected');
  nav.replace('#review/pair/L2-L1');
  assert.deepEqual(calls, [['push', '#review/view/rejected'], ['replace', '#review/pair/L2-L1']]);
  assert.equal(nav.read(), '#review/pair/L2-L1');

  let fired = 0;
  clock.set(() => { fired += 1; }, 1);
  clock.clear(clock.set(() => { fired += 10; }, 1));
  await new Promise((resolve) => { setTimeout(resolve, 25); });
  assert.equal(fired, 1, 'a timer that is set fires once; one that is cleared does not');

  set('window', { localStorage: local, addEventListener: (type, listener) => heard.push([type, listener]) });
  const listener = () => {};
  browserStorageEvents(listener);
  assert.ok(heard.length === 1 && heard[0][0] === 'storage' && heard[0][1] === listener, 'the window\'s "storage" event');

  const queries = [];
  set('matchMedia', (query) => { queries.push(query); return { matches: true }; });
  assert.deepEqual([browserNarrow(), queries], [true, ['(max-width: 1023px)']], 'the width under which app.css shows one column at a time');
  set('matchMedia', () => ({ matches: false }));
  assert.equal(browserNarrow(), false);
  delete globalThis.matchMedia;
  assert.equal(browserNarrow(), false, 'no matchMedia: a wide window');

  // A screen that is given none of them uses these: the page (app.mjs) passes none.
  set('matchMedia', () => ({ matches: true }));
  const dom = installDom();
  t.after(dom.remove);
  const server = new Server(model());
  const screen = new ReviewScreen(dom.el('main'), { project: () => ({ projectRoot: '/work/app' }), request: server.request });
  screen.show();
  await server.flush();
  assert.equal(heard.length, 2, 'it listens for the other windows\' drafts');
  screen.decide(screen.rows.get('e_c3').row, 'confirm');
  assert.deepEqual(stored(local).map((entry) => entry.edgeId), ['e_c3'], 'its draft is in localStorage');
  assert.match(screen.noticeBox.textContent, /8871/);
  screen.pick({ kind: 'view', view: 'rejected' });
  assert.deepEqual(calls.at(-1), ['push', '#review/view/rejected']);
  await server.flush();
  const open = screen.rows.get('e_r1').open;
  await open.fire('click', { detail: 1 });
  assert.equal(screen.root.dataset.pane, 'evidence');
  assert.ok(focusOn(screen.evidenceBox), 'narrow by the window\'s own word');
  assert.deepEqual(server.faults, []);
});

test('requests: an Edge id is one segment of the path whatever text it is, and a list or an evidence read that a newer one replaced is given up', async (t) => {
  // The stored draft is text from outside the page: an id in it that is no Edge id must not name another route.
  const world = model();
  world.queue[0] = { ...world.queue[0], id: 'e c/3?' };
  const ui = mount(t, { world, storage: memory(draftOf(['../find?kind=x#', 'confirm'])) });
  ui.screen.show();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  await ui.server.answer(ui.server.waiting('/api/find')[0]);
  assert.deepEqual([ui.screen.draft.size, ui.server.waiting('/api/review/edges/')], [0, []], 'an entry whose id is no Edge id is not taken from storage: it names no Edge, and no route');
  ui.timers.run();
  await settled();
  const shown = ui.server.waiting('/api/review/edges/')[0];
  assert.equal(shown.path, '/api/review/edges/e%20c%2F3%3F', 'the evidence of the selected row');
  await ui.server.fail(shown, 'NOT_FOUND');
  // The same for a decision on that row, when a later reading of the model has to ask about its Edge alone.
  await ui.toggle('e c/3?', 'confirm').click();
  ui.world.queue = ui.world.queue.slice(1);
  ui.screen.reload();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]);
  await ui.server.answer(ui.server.waiting('/api/find')[0]);
  const drafted = ui.server.waiting('/api/review/edges/')[0];
  assert.equal(drafted.path, '/api/review/edges/e%20c%2F3%3F', 'a drafted Edge that is read alone');
  await ui.server.fail(drafted, 'NOT_FOUND');
  assert.deepEqual(linesOf(trayOf(ui).gone).map((item) => item.dataset.edge), ['e c/3?']);
  assert.deepEqual(ui.server.faults.splice(0), [shown.path, drafted.path].map((path) => `${path} is no route of review-contract.json`),
    'the stand-in server, like the real one, knows no Edge of such a name');
  await ui.server.flush();

  // Two rows opened one after the other: the first read is given up, so its answer cannot be drawn over the second.
  ui.screen.select('e_a1', { now: true });
  ui.screen.select('e_b2', { now: true });
  const [first, second] = ui.server.asked('/api/review/edges/').slice(-2);
  assert.deepEqual([first.path, first.signal.aborted, second.signal.aborted], ['/api/review/edges/e_a1', true, false]);
  await ui.server.flush();
  // Two lanes picked one after the other: the same for the list.
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' });
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  const [older, newer] = ui.server.asked('/api/find').slice(-2);
  assert.deepEqual([older.params.pair, older.signal.aborted, newer.signal.aborted], ['L3-L1', true, false]);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_r1']);

  // The page never asks for a page before the first one.
  const asked = ui.server.calls.length;
  ui.screen.turn(-1);
  await settled();
  assert.equal(ui.server.calls.length, asked);
});

test('the cursor rests 150 ms on a row before its evidence is asked for, and a row that is gone is not asked about', async (t) => {
  assert.equal(EVIDENCE_REST_MS, 150, 'the time docs/gui.md gives');
  const ui = await opened(t);
  const list = ui.root.querySelector('.rv-list');
  assert.deepEqual(ui.timers.waiting.map((entry) => entry.ms), [EVIDENCE_REST_MS]);
  await list.fire('keydown', { key: 'ArrowDown', target: ui.row('e_c3').querySelector('button.rv-open') });
  assert.deepEqual([ui.row('e_a1').scrolledTo, ui.row('e_a1').scrolledIn.options], [1, { block: 'nearest' }], 'the row the arrow key reached is brought into sight');
  assert.deepEqual(ui.timers.waiting.map((entry) => entry.ms), [EVIDENCE_REST_MS], 'one rest, for the row the cursor is on');
  ui.screen.pick({ kind: 'lane', pair: 'L3-L1', type: 'depends_on' }); // the rows go before the rest is over
  assert.deepEqual(ui.timers.waiting, [], 'the rest of a row that is gone does not fire');
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/review/edges/').length, 0);
});

test('small things a viewer relies on: the fold stays open, a click on a row selects it, a page starts at its top, tooltips name the keys', async (t) => {
  const world = model();
  world.queue = [...Array.from({ length: 60 }, (_, index) => edgeRow(`e_${String(index).padStart(3, '0')}`, REQ_A, HUB1, { hubRows: 60 })), ...world.queue.slice(3)];
  world.lanes[0] = lane('L2', 'L1', 'depends_on', 60);
  const ui = await opened(t, { world });
  const list = ui.root.querySelector('.rv-list');
  const fold = () => ui.root.querySelector('#rv-fold-related');
  await ui.root.querySelector('button.rv-fold').click();
  assert.equal(fold().hidden, false);
  ui.screen.reload(); // the lanes are drawn again with the new summary
  await ui.server.flush();
  assert.equal(fold().hidden, false, 'a fold the viewer opened stays open');
  assert.equal(ui.root.querySelector('button.rv-fold').getAttribute('aria-expanded'), 'true');

  const row = ui.row('e_002');
  await row.fire('click', { target: row.querySelector('.rv-reason') });
  assert.equal(ui.screen.selected, 'e_002', 'a click on the text of a row selects the row');
  assert.equal(ui.server.asked('/api/review/edges/').at(-1).path, '/api/review/edges/e_002', 'and reads its evidence at once');
  await ui.server.flush();
  await row.fire('click', { target: ui.toggle('e_003', 'confirm') });
  assert.equal(ui.screen.selected, 'e_002', 'a click on a button is that button\'s own');

  list.scrollTop = 900;
  await ui.root.querySelector('.rv-pager').querySelectorAll('button')[1].click();
  await ui.server.flush();
  assert.equal(list.scrollTop, 0, 'the next page starts at its top');

  const first = ui.rows()[0];
  assert.deepEqual(first.querySelectorAll('.rv-decide button').map((button) => button.getAttribute('title')),
    [S.review.decisionTitle.confirm, S.review.decisionTitle.reject, S.review.decisionTitle.defer]);
  for (const [key, decision] of [['C', 'confirm'], ['R', 'reject'], ['D', 'defer']]) {
    for (const strings of [S, KO]) assert.match(strings.review.decisionTitle[decision], new RegExp(`\\(${key}\\)`), 'the tooltip names the key');
  }
  assert.equal(first.querySelector('.rv-node').getAttribute('title'), 'L2 · requirement · draft', 'what kind of Node the row starts from');
  assert.deepEqual([S.review.tabLabel(1), S.review.tabLabel(2)], ['Review, 1 suggested Edge left', 'Review, 2 suggested Edges left']);
});

test('the draft as it is stored and read: a version, a note cut to its limit, no note for an Edge that left the queue, nothing stored without a project', async (t) => {
  const storage = memory();
  draftWrite(storage, KEY, new Map([['e_a1', { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }]]));
  assert.equal(JSON.parse(storage.data.get(KEY)).version, 1, 'a later format can tell this one');
  const long = memory({ [KEY]: JSON.stringify({ version: 1, entries: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '가'.repeat(600) }] }) });
  assert.equal(Array.from(draftRead(long, KEY).get('e_a1').note).length, NOTE_MAX, 'a stored note over the limit is cut when it is read');

  // "Reopen" drafted on e_c3, which is suggested again: its row is in the queue, its decision is listed apart.
  const ui = await opened(t, { storage: memory(draftOf(['e_c3', 'reopen', 1, 'was rejected by mistake'])) });
  const field = ui.root.querySelector('#rv-note');
  assert.deepEqual([ui.screen.selected, field.disabled, field.value], ['e_c3', true, ''], 'the note of a decision that no longer stands is not edited from the row');
  assert.match(ui.text('.rv-gone'), /was rejected by mistake/);

  // The page does not know its project (the facts did not come): nothing can be stored, and the tray says so.
  const lost = await opened(t, { project: null });
  await lost.toggle('e_c3', 'confirm').click();
  const notice = lost.root.querySelector('.rv-notice');
  assert.deepEqual([lost.storage.data.size, notice.textContent, notice.classList.contains('unsaved')], [0, S.review.draftUnsaved(1), true]);
});

test('the evidence says when a ChangeSet was applied or only made, and marks a code file that is no Artifact', async (t) => {
  const world = model();
  const file = (id, artifactId) => ({ id, path: `src/${id}.java`, anchor: null, headingPath: [], wholeFile: true, artifactId, units: ['Unit'], unitTotal: 1 });
  world.evidenceExtra.e_c3 = { evidence: { sectionTotal: 2, sections: [file('known', 'a_0001'), file('loose', null)] },
    changeSet: like(EVIDENCE.result.changeSet, { id: 'chg_0001', appliedAt: '2026-11-09T12:09:17Z', createdAt: '2026-11-07T07:00:00Z', summary: null, operationId: 'op_edge_001' }) };
  world.evidenceExtra.e_a1 = { changeSet: like(EVIDENCE.result.changeSet, { id: 'chg_0002', appliedAt: null, createdAt: '2026-11-08T08:00:00Z', summary: null, operationId: 'op_edge_002' }) };
  const ui = await opened(t, { world });
  await ui.rest();
  const panel = ui.root.querySelector('.rv-evidence');
  const facts = () => panel.querySelectorAll('dl.facts').flatMap((list) => list.children.map((child) => child.textContent));
  assert.deepEqual(facts(), ['ChangeSet', 'chg_0001', S.review.applied, localTime('2026-11-09T12:09:17Z'), S.review.operation, 'op_edge_001'], 'when it was applied, not when it was made two days before');
  assert.deepEqual(panel.querySelectorAll('.rv-file').map((line) => [line.querySelector('code.path').textContent, line.querySelectorAll('.pill').map((pill) => pill.textContent)]),
    [['src/known.java', []], ['src/loose.java', [S.unregistered]]]);
  ui.screen.select('e_a1', { now: true });
  await ui.rest();
  assert.deepEqual(facts(), ['ChangeSet', 'chg_0002', S.review.created, localTime('2026-11-08T08:00:00Z'), S.review.operation, 'op_edge_002'], 'a ChangeSet that was not applied yet: when it was made');
});

test('a failed summary after a good one takes the number off the tab, in words too; a list that fails with NOT_FOUND is a failure unless a Node was asked for', async (t) => {
  const ui = await opened(t);
  assert.equal(ui.tab.getAttribute('aria-label'), S.review.tabLabel(6));
  ui.screen.reload();
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'INTERNAL_ERROR');
  assert.deepEqual([ui.tab.textContent, ui.tab.getAttribute('aria-label')], ['Review', null], 'a screen reader is not told the number of before');

  const lanes = await opened(t, { hash: '#review/pair/L2-L1/depends_on' });
  lanes.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  lanes.screen.reload();
  await settled();
  await lanes.server.answer(lanes.server.waiting('/api/review/summary')[0]);
  await lanes.server.fail(lanes.server.waiting('/api/find')[0], 'NOT_FOUND');
  assert.equal(lanes.root.querySelector('.rv-list .error').dataset.code, 'NOT_FOUND', 'the list shows its failure');
  assert.deepEqual([lanes.nav.hash, lanes.page.toasts], ['#review/pair/L2-L1/depends_on', []], 'and the address stays: no Node was named, so none is missing');
});

test('an address that names in other words the list already shown reads no list, and shows the evidence that came while the tab was away', async (t) => {
  const ui = await opened(t); // the bare #review shows the first lane
  ui.screen.select('e_a1', { now: true });
  await settled();
  ui.page.open = false; // the viewer goes to another tab; the evidence answer comes there and is dropped
  await ui.server.flush();
  ui.page.open = true;
  ui.nav.hash = '#review/pair/L2-L1/depends_on';
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']); // back, by an address that names that first lane
  await settled();
  assert.deepEqual([ui.server.asked('/api/find').length, ui.server.asked('/api/review/edges/').length], [1, 1], 'the list is on screen already, and the answer that came is kept');
  assert.match(ui.text('.rv-evidence'), /the whole reason of e_a1/, 'no list answer will come to draw the evidence: opening the address does');
});

test('the Korean texts of the tab are Korean: only model words and numbers read the same in both languages', () => {
  const leaves = (words, path = '') => Object.entries(words).flatMap(([key, value]) => (typeof value === 'string' ? [[`${path}${key}`, value]]
    : typeof value === 'function' ? [[`${path}${key}`, value(2, 3, 4, 5, 6)]] : value && typeof value === 'object' ? leaves(value, `${path}${key}.`) : []));
  const english = new Map(leaves(S.review));
  const same = leaves(KO.review).filter(([key, text]) => english.get(key) === text).map(([key]) => key);
  assert.deepEqual(same, ['laneTitle', 'origin', 'batch.table.edge', 'noteCount'], 'the counts by status, the origin and the Edge column (model words), and the counter of the note');
});
