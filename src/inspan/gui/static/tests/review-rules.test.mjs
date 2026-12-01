// The write side of the Review tab, third part: what the page does when the work folder is not what it
// last read (another profile, another window, a terminal), when two batches are being replaced one after
// the other, and the rules of the draft, the tray and the lost answers that are held one by one here.
// The screen runs on the stand-in DOM against the stand-in server (review-standin.mjs), which keeps to
// review-contract.json.
import assert from 'node:assert/strict';
import test from 'node:test';

import { DEFER_MAX, NOTE_CHARS, blockedWords, cycleWay, noteFit, noteFitAt, refusalOf } from '../review-batch.mjs';
import { CHECK_DEFERS, HELD_PAGES, LIST_FOLD, LOST_PAGES, PAGE, SEEK_PAGES, STORED_MAX, draftRead, draftReplaces } from '../review.mjs';
import { S } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { installDom, settled } from './fake-dom.mjs';
import { errorSample } from './review-contract.mjs';
import { EDIT, FLOW_D, FLOW_E, HUB1, HUB2, KEY, REQ_B, Server, browserData, cardOn, countOf, draftOf, edgeRow, entriesOf, focusOn, focused, like, kinds, lane, linesOf, memory, model, mount, namesOf, opened, prepareIn, press, stored, storedReplaces, storedWhole, trayOf } from './review-standin.mjs';

const F = S.review.refused;

// The screen on a server with the review writes (inspan gui without --read-only), opened at an address of the tab.
async function at(t, parts, options) {
  const ui = mount(t, { project: EDIT, ...options });
  ui.nav.hash = parts.length ? `#review/${parts.join('/')}` : '#review';
  ui.screen.openRoute(parts);
  await ui.server.flush();
  return ui;
}

const againOn = (ui) => cardOn(ui).querySelector('button.rv-again');

// Two batches in the work folder, and [Prepare again] pressed on the first: its two decisions are back in the tray.
async function twoBatches(t, options = {}) {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }, { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'as prepared' }] });
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_b2', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['batch', first.id], { world, ...options });
  await againOn(ui).click();
  return { world, first, second, ui };
}

// --- one batch is replaced at a time ----------------------------------------------------------------------
test('[Prepare again] on a second batch while a decision of the batch being replaced was changed here changes nothing: the draft and the storage are as they were, nothing is sent, and the tray says why with a link to that batch', async (t) => {
  const { first, second, ui } = await twoBatches(t);
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  await ui.toggle('e_d4', 'reject').click(); // the batch holds "confirm"
  const { note, refused, replace } = trayOf(ui);
  note.value = 'why I changed my mind';
  await note.fire('input');
  const before = ui.storage.data.get(KEY);
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  const [calls, toasts] = [ui.server.calls.length, ui.page.toasts.length];
  againOn(ui).focus();
  await againOn(ui).click();
  await ui.server.flush();
  assert.equal(ui.storage.data.get(KEY), before, 'the stored draft is as it was, character for character');
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: 'why I changed my mind' }, { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'as prepared' }],
    'the changed decision and its note are still in the draft');
  assert.equal(storedReplaces(ui.storage).id, first.id, 'and the first batch is still the one being replaced');
  assert.equal(ui.server.calls.length, calls, 'no request was sent');
  assert.deepEqual(ui.page.toasts.slice(toasts), [], 'and no toast says that something was put back');
  assert.equal(refused.hidden, false, 'the tray says why, where refusals stand');
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.again);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.code.REPLACING(first.hash8, 1), 'the batch by its hash8, and how many of its decisions were changed here');
  assert.ok(replace.textContent.includes(first.id) && !replace.textContent.includes(second.id));
  assert.ok(focusOn(againOn(ui)), 'the keyboard stays on the button that was pressed');
  // The link leads to the card of the batch that is being replaced.
  const link = refused.querySelector('.rv-refusedhead button.rv-batchlink');
  assert.equal(link.textContent, first.id);
  await link.click();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, first.id);
  // [Prepare batch] prepares it with the changed decision, and what was said goes with the replacing.
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: 'why I changed my mind' },
    { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'as prepared' }], supersedes: first.id });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([first.state, second.state, refused.hidden], ['superseded', 'open', true]);
  for (const strings of [S, KO]) {
    const one = strings.review.refused.code.REPLACING('bbbbbbb1', 1);
    assert.ok(one.includes('bbbbbbb1') && one.includes('1') && one.includes(`[${strings.review.prepare}]`) && one.includes(`[${strings.review.replaceKeep}]`), one);
    assert.ok(strings.review.refused.code.REPLACING('bbbbbbb1', 3).includes('3'));
    assert.ok(strings.review.refused.title.again.includes(`[${strings.review.batch.prepareAgain}]`));
  }
  assert.match(KO.review.refused.code.REPLACING('bbbbbbb1', 2), /[가-힣]/);
});

test('a decision of the batch being replaced that was taken back, or whose note alone was changed, counts as changed too; a stored draft that does not say what the batch holds is not let go either', async (t) => {
  // Taken back: the Edge would return to the queue with the new batch. Letting the old batch go drops that.
  let { first, second, ui } = await twoBatches(t);
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  await ui.toggle('e_d4', 'confirm').click(); // the pressed decision pressed again
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm']]);
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  await againOn(ui).click();
  assert.deepEqual([kinds(ui.storage), storedReplaces(ui.storage).id], [[['e_a1', 'confirm']], first.id]);
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, F.code.REPLACING(first.hash8, 1));
  // Another note alone.
  ({ first, second, ui } = await twoBatches(t));
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  await ui.row('e_a1').querySelector('button.rv-open').click();
  trayOf(ui).note.value = 'as prepared, and one more word';
  await trayOf(ui).note.fire('input');
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  await againOn(ui).click();
  assert.equal(stored(ui.storage).find((item) => item.edgeId === 'e_a1').note, 'as prepared, and one more word');
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, F.code.REPLACING(first.hash8, 1));
  // A draft stored without what the batch holds (written by hand): the page cannot tell, so nothing is let go.
  ({ first, second, ui } = await twoBatches(t));
  const whole = JSON.parse(ui.storage.data.get(KEY));
  delete whole.replaces.holds;
  delete whole.replaces.hash8;
  ui.storage.data.set(KEY, JSON.stringify(whole));
  ui.screen.storageChanged({ key: KEY, storageArea: ui.storage });
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  await againOn(ui).click();
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'confirm'], ['e_a1', 'confirm']]);
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, F.code.REPLACING(first.id, 2), 'the batch is named by its id when the draft has no hash8 of it');
});

test('[Prepare again] on a second batch while nothing of the first was changed lets the first go, and the toast says that it stays as it is', async (t) => {
  const { first, second, ui } = await twoBatches(t);
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  const calls = ui.server.calls.length;
  await againOn(ui).click();
  await ui.server.flush();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_b2', decision: 'reject', revision: 1, note: '' }], 'the decisions of the first batch left the tray: the batch holds them as they were');
  assert.deepEqual(draftReplaces(ui.storage, KEY), { id: second.id, edgeIds: ['e_b2'], leftOut: [], hash8: second.hash8, holds: [{ edgeId: 'e_b2', decision: 'reject', revision: 1, note: '' }] });
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.restored(1, 0, first.hash8), 'info']);
  assert.equal(trayOf(ui).refused.hidden, true);
  assert.equal(ui.server.posts().length, 0);
  assert.equal(ui.server.calls.length, calls, 'nothing is asked for it');
  for (const strings of [S, KO]) {
    assert.ok(strings.review.restored(1, 0, 'bbbbbbb1').includes('bbbbbbb1'), 'one clause names the batch that stays');
    assert.ok(!strings.review.restored(1, 0, null).includes('null') && strings.review.restored(2, 1, 'bbbbbbb1').startsWith(strings.review.restored(2, 1, null).replace(/\.$/, '')));
  }
  assert.equal(first.state, 'open');
});

test('[Keep that batch] takes every decision of that batch out of the tray; when one of them was changed here the toast says how many changes went with it, and without a change it says nothing', async (t) => {
  let { first, second, ui } = await twoBatches(t, { storage: memory(draftOf(['e_c3', 'defer'])) }); // a decision of the viewer's own is in the draft too
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  await ui.toggle('e_d4', 'reject').click();
  trayOf(ui).note.value = 'a note typed here';
  await trayOf(ui).note.fire('input');
  ui.screen.pick({ kind: 'batch', id: second.id });
  await ui.server.flush();
  await againOn(ui).click(); // refused: the first batch is being replaced with a changed decision
  assert.equal(trayOf(ui).refused.hidden, false);
  let toasts = ui.page.toasts.length;
  await trayOf(ui).replace.querySelector('button.rv-keepbatch').click();
  assert.deepEqual([kinds(ui.storage), storedReplaces(ui.storage)], [[['e_c3', 'defer']], null], 'the decisions of that batch left the tray, as the button says; the viewer\'s own stays');
  assert.deepEqual(ui.page.toasts.slice(toasts), [[S.review.replaceDropped(first.hash8, 1), 'info']], 'one changed decision went with them, and the page says so');
  assert.equal(trayOf(ui).refused.hidden, true, 'what the refused [Prepare again] said goes with the replacing');
  await againOn(ui).click(); // and the second batch can be prepared again now
  assert.deepEqual([kinds(ui.storage), ui.page.toasts.at(-1)], [[['e_c3', 'defer'], ['e_b2', 'reject']], [S.review.restored(1, 0, null), 'info']]);
  assert.equal(ui.server.posts().length, 0);
  assert.equal(first.state, 'open');
  // A decision that was taken back is not in the tray: nothing of it is dropped, and nothing is said of it.
  ({ first, ui } = await twoBatches(t));
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  await ui.toggle('e_d4', 'confirm').click();
  toasts = ui.page.toasts.length;
  await trayOf(ui).replace.querySelector('button.rv-keepbatch').click();
  assert.deepEqual([stored(ui.storage), ui.page.toasts.slice(toasts)], [[], []]);
  // Nothing changed: nothing of the viewer is lost, and nothing is said (as before).
  ({ first, ui } = await twoBatches(t));
  toasts = ui.page.toasts.length;
  await trayOf(ui).replace.querySelector('button.rv-keepbatch').click();
  assert.deepEqual([stored(ui.storage), ui.page.toasts.slice(toasts)], [[], []]);
  for (const strings of [S, KO]) {
    assert.ok(strings.review.replaceDropped('bbbbbbb1', 2).includes('bbbbbbb1') && strings.review.replaceDropped('bbbbbbb1', 2).includes('2'));
    assert.notEqual(strings.review.replaceDropped('bbbbbbb1', 1), strings.review.replaceDropped('bbbbbbb1', 2));
  }
});

// --- "in another batch": what a reading of the work folder says is the whole truth for what it covers ------
// The requests since `from`, each as "GET /api/find batched".
const since = (ui, from) => ui.server.calls.slice(from).map((call) => `${call.method} ${call.path}${call.params && call.params.view ? ` ${call.params.view}` : ''}`);

// Another profile works on the same work folder: its request is carried out by a server of its own.
async function elsewhere(world, path, body = {}) {
  const other = new Server(world);
  other.request(path, { method: 'POST', body }).then(() => {}, () => {});
  await other.flush();
}

// A drafted confirm on e_a1. Another profile prepared a batch with that Edge after this window read the
// folder, so the press was refused with "overlap": the decision stands "in another batch" and is not sent.
async function heldElsewhere(t, { more = [] } = {}) {
  const world = model();
  const ui = await opened(t, { world, project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'mine', namesOf(world.queue[1])], ...more)) });
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const pressed = press(ui, trayOf(ui).prepare);
  await ui.server.flush();
  await pressed;
  assert.equal(ui.screen.standing('e_a1'), 'held');
  assert.equal(trayOf(ui).prepare.disabled, true);
  return { world, ui, theirs };
}

test('a drafted decision whose Edge another profile\'s batch held is free again one move after that batch was abandoned: [Prepare batch] is on, and one request carries the decision', async (t) => {
  const { world, ui, theirs } = await heldElsewhere(t);
  const { prepare, why, refused, held } = trayOf(ui);
  assert.ok(refused.textContent.includes(theirs.id), 'the refusal names the batch that holds the Edge');
  await elsewhere(world, `/api/review/sessions/${theirs.id}/abandon`);
  assert.equal(world.queue.some((row) => row.id === 'e_a1'), true, 'the Edge is back in the queue');
  let from = ui.server.calls.length;
  ui.screen.pick({ kind: 'view', view: 'rejected' }); // one move, to any list
  await ui.server.flush();
  assert.deepEqual(since(ui, from).sort(), ['GET /api/find batched', 'GET /api/find rejected', 'GET /api/review/summary'],
    'with the list and the numbers the page reads once more which Edges the batches hold: one request');
  assert.equal(ui.screen.standing('e_a1'), 'ok');
  assert.deepEqual([prepare.disabled, why.textContent, held.hidden], [false, S.review.prepareWhy.ready(1), true]);
  assert.equal(refused.hidden, true, 'what the refusal said of that batch is not about the draft any more');
  // With no decision set aside a move costs what it cost before: the list and the numbers.
  from = ui.server.calls.length;
  ui.screen.pick({ kind: 'top' });
  await ui.server.flush();
  assert.deepEqual(since(ui, from).sort(), ['GET /api/find queue', 'GET /api/review/summary']);
  assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
  const pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts().at(-1).body, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'mine' }] });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([ui.server.posts().length, stored(ui.storage), cardOn(ui).dataset.state], [2, [], 'open'], 'the refused press and the one that carried the decision');
});

test('while that batch still holds the Edge a move reads the same and changes nothing; the move to a card reads no list, and a server that cannot be read leaves the decision set aside', async (t) => {
  const { ui, theirs } = await heldElsewhere(t);
  const { prepare } = trayOf(ui);
  let from = ui.server.calls.length;
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  await ui.server.flush();
  assert.deepEqual(since(ui, from).sort(), ['GET /api/find batched', 'GET /api/find rejected', 'GET /api/review/summary']);
  assert.deepEqual([ui.screen.standing('e_a1'), prepare.disabled], ['held', true]);
  assert.deepEqual(ui.screen.heldBy.get('e_a1'), { id: theirs.id, state: 'open', decision: 'reject' }, 'the list says what the batch decided');
  from = ui.server.calls.length;
  ui.screen.pick({ kind: 'batch', id: theirs.id });
  await ui.server.flush();
  assert.deepEqual(since(ui, from), [`GET /api/review/sessions/${theirs.id}`], 'a card is one request');
  // The batched list cannot be read on the next move: nothing is known, so nothing is freed.
  from = ui.server.calls.length;
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  await settled();
  for (let round = 0; round < 5; round += 1) {
    for (const call of ui.server.waiting()) await (call.params && call.params.view === 'batched' ? ui.server.fail(call, 'NETWORK') : ui.server.answer(call));
  }
  assert.ok(since(ui, from).includes('GET /api/find batched'));
  assert.deepEqual([ui.screen.standing('e_a1'), prepare.disabled], ['held', true]);
});

test('the numbers that come while the check of the draft is asking for an Edge are not lost on it: which Edges the batches hold is read when that check ends, and the decision a batch holds is set aside', async (t) => {
  const world = model();
  const names = namesOf(world.queue[1]);
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] }); // another profile's batch holds the Edge
  const ui = mount(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm', 1, 'mine', names])) });
  ui.nav.hash = '#review/pair/L2-L1/depends_on';
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  await settled();
  // The list answers first; the numbers and the Edge the check asks for are on their way.
  const late = (call) => call.path === '/api/review/summary' || call.path === '/api/review/edges/e_a1';
  for (let round = 0; round < 6; round += 1) {
    for (const call of ui.server.waiting()) if (!late(call)) await ui.server.answer(call);
    await settled();
  }
  assert.deepEqual(ui.server.waiting().map((call) => call.path).sort(), ['/api/review/edges/e_a1', '/api/review/summary']);
  const batched = () => ui.server.calls.filter((call) => call.params && call.params.view === 'batched').length;
  await ui.server.answer(ui.server.waiting().find((call) => call.path === '/api/review/summary'));
  await settled();
  assert.equal(batched(), 0, 'the check that is on its way does not ask in the middle');
  await ui.server.answer(ui.server.waiting().find((call) => call.path === '/api/review/edges/e_a1'));
  await ui.server.flush();
  assert.equal(batched(), 1, 'the batched list was read once, when the check ended');
  assert.deepEqual([ui.screen.standing('e_a1'), trayOf(ui).prepare.disabled, linesOf(trayOf(ui).held).length], ['held', true, 1]);
  assert.ok(linesOf(trayOf(ui).held)[0].textContent.includes(theirs.id));
});

test('the card of a batch that is closed frees the Edges this page had set aside for it at once, without a move; a card of a batch that holds them sets them aside', async (t) => {
  const { world, ui, theirs } = await heldElsewhere(t);
  const { prepare, why, refused } = trayOf(ui);
  await elsewhere(world, `/api/review/sessions/${theirs.id}/abandon`);
  const from = ui.server.calls.length;
  ui.screen.pick({ kind: 'batch', id: theirs.id });
  await ui.server.flush();
  assert.deepEqual(since(ui, from), [`GET /api/review/sessions/${theirs.id}`]);
  assert.equal(cardOn(ui).dataset.state, 'abandoned');
  assert.deepEqual([ui.screen.standing('e_a1') === 'held', prepare.disabled, why.textContent, refused.hidden], [false, false, S.review.prepareWhy.ready(1), true],
    'the tray is drawn anew with the card: the decision can be sent');
  // The other way round: a card that shows an open batch with a drafted Edge sets that decision aside at once.
  const again = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  ui.screen.pick({ kind: 'batch', id: again.id });
  await ui.server.flush();
  assert.deepEqual([ui.screen.standing('e_a1'), prepare.disabled], ['held', true]);
  assert.equal(linesOf(trayOf(ui).held).length, 1);
});

test('the card of a closed batch frees only the Edges it held itself: one that another batch holds now stays set aside', async (t) => {
  const { world, ui, theirs } = await heldElsewhere(t);
  await elsewhere(world, `/api/review/sessions/${theirs.id}/abandon`);
  const now = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] }); // the other profile prepared it again
  ui.screen.pick({ kind: 'view', view: 'rejected' });
  await ui.server.flush();
  assert.equal(ui.screen.heldBy.get('e_a1').id, now.id, 'the move showed which batch holds the Edge now');
  ui.screen.pick({ kind: 'batch', id: theirs.id }); // the card of the abandoned batch names the Edge too
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.state, 'abandoned');
  assert.deepEqual([ui.screen.standing('e_a1'), ui.screen.heldBy.get('e_a1').id, trayOf(ui).prepare.disabled], ['held', now.id, true]);
  const line = linesOf(trayOf(ui).held)[0];
  assert.ok(line.textContent.includes(now.id) && !line.textContent.includes(theirs.id));
});

test('"In batches" read whole is all there is to know of held Edges: an Edge it does not name is free, nothing more is asked for it, and the list of batches frees the Edges of a closed batch by itself', async (t) => {
  // The batched list alone (the list of batches has not answered yet).
  let { world, ui, theirs } = await heldElsewhere(t);
  await elsewhere(world, `/api/review/sessions/${theirs.id}/abandon`);
  let from = ui.server.calls.length;
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await settled();
  let batches = () => ui.server.waiting('/api/review/sessions');
  assert.equal(batches().length, 1);
  const [later] = batches();
  await ui.server.flush(later);
  assert.equal(ui.screen.standing('e_a1'), 'ok', 'the list of the Edges in batches was read to its end and does not name the Edge');
  assert.deepEqual([trayOf(ui).prepare.disabled, trayOf(ui).refused.hidden], [false, true]);
  await ui.server.flush();
  assert.deepEqual(since(ui, from).sort(), ['GET /api/find batched', 'GET /api/review/sessions', 'GET /api/review/summary'], 'the list on screen is the reading of the held Edges: it is not asked for a second time');
  // The list of batches alone (the batched list has not answered yet).
  ({ world, ui, theirs } = await heldElsewhere(t));
  batches = () => ui.server.waiting('/api/review/sessions');
  await elsewhere(world, `/api/review/sessions/${theirs.id}/abandon`);
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await settled();
  await ui.server.answer(batches()[0]); // nothing else has answered: not the numbers, not the Edges in batches
  assert.equal(ui.root.querySelector(`button.rv-session[data-session="${theirs.id}"]`).querySelector('.rv-state').dataset.state, 'abandoned');
  assert.deepEqual([ui.screen.standing('e_a1'), trayOf(ui).prepare.disabled, trayOf(ui).refused.hidden], ['ok', false, true], 'the batch is listed as abandoned: what it held is free at once');
  await ui.server.flush();
  // A batch that still holds its Edge keeps it set aside, and the tray lists it with that batch.
  ({ world, ui, theirs } = await heldElsewhere(t));
  from = ui.server.calls.length;
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  assert.deepEqual(since(ui, from).filter((line) => line.includes('batched')), ['GET /api/find batched']);
  assert.deepEqual([ui.screen.standing('e_a1'), trayOf(ui).prepare.disabled], ['held', true]);
});

// --- an answer that did not come ---------------------------------------------------------------------------
// A draft of one decision, [Prepare batch] pressed, and the request waiting for its answer.
async function prepareSent(t, { world = model(), note = '', edgeId = 'e_a1' } = {}) {
  const row = world.queue.find((item) => item.id === edgeId);
  const storage = memory(draftOf([edgeId, 'confirm', 1, note, namesOf(row)]));
  const ui = await opened(t, { world, project: EDIT, storage });
  return { world, storage, ui, send: async () => {
    const pressed = press(ui, trayOf(ui).prepare);
    await settled();
    return { pressed, post: ui.server.posts().at(-1) };
  } };
}

test('after a lost answer to [Prepare batch] a batch that holds the same decisions with other notes is not the batch that was prepared: the draft stays, and the tray names that batch with a link to its card', async (t) => {
  const { world, storage, ui, send } = await prepareSent(t, { note: 'MY NOTE: checked against the spec, section 4' });
  // Another profile prepares the same decision with its own note after this window read the model.
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'their note' }] });
  const before = storage.data.get(KEY);
  const { pressed, post } = await send();
  const toasts = ui.page.toasts.length;
  await ui.server.lose(post, { carried: false }); // had it arrived, the answer would have been a refusal
  await ui.server.flush();
  await pressed;
  const { refused } = trayOf(ui);
  assert.equal(storage.data.get(KEY), before, 'nothing was taken out of the draft: the note this person wrote is in no batch');
  assert.deepEqual(ui.page.toasts.slice(toasts), [], 'nothing says that the batch was prepared');
  assert.equal(cardOn(ui), null, 'and no card is opened as if it were this person\'s batch');
  assert.equal(world.sessions.length, 1);
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.lost.otherNotes(theirs.hash8));
  for (const strings of [S, KO]) assert.ok(strings.review.refused.lost.otherNotes('bbbbbbb1').includes('bbbbbbb1'));
  const link = refused.querySelector('.rv-refusedhead button.rv-batchlink');
  assert.equal(link.textContent, theirs.id);
  await link.click();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, theirs.id);
  assert.equal(cardOn(ui).querySelector('.rv-cardnote').textContent, 'their note');
});

test('the batch that was prepared is known by its notes as the server stores them: white space around a note that was sent is not another note, and a batch without the note that was sent is another batch', async (t) => {
  // A note with spaces around it (also the wide space of a Korean keyboard): the server stores it without them.
  let { world, storage, ui, send } = await prepareSent(t, { note: ' 　as written \t' });
  let { pressed, post } = await send();
  assert.equal(post.body.decisions[0].note, ' 　as written \t', 'the note is sent as it was written');
  await ui.server.lose(post, { carried: true });
  await ui.server.flush();
  await pressed;
  assert.equal(world.sessions[0].decisions[0].note, 'as written');
  assert.deepEqual(ui.page.toasts.at(-1), [F.lost.prepared(world.sessions[0].hash8), 'info']);
  assert.deepEqual([stored(storage), cardOn(ui).dataset.session, trayOf(ui).refused.hidden], [[], world.sessions[0].id, true], 'the draft went into that batch, and its card is shown');
  // No note was sent, and a batch of the same decision carries one: not the batch of this press.
  ({ world, storage, ui, send } = await prepareSent(t));
  const noted = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'a note' }] });
  ({ pressed, post } = await send());
  await ui.server.lose(post, { carried: false });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([kinds(storage), trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent], [[['e_a1', 'confirm']], F.lost.otherNotes(noted.hash8)]);
  // A note was sent, and the batch of the same decision carries none.
  ({ world, storage, ui, send } = await prepareSent(t, { note: 'mine' }));
  const bare = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  ({ pressed, post } = await send());
  await ui.server.lose(post, { carried: false });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([kinds(storage), trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent], [[['e_a1', 'confirm']], F.lost.otherNotes(bare.hash8)]);
  // No batch holds what was sent at all: the words of a request that was not carried out, and no link.
  ({ world, storage, ui, send } = await prepareSent(t, { note: 'mine' }));
  prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1, note: 'mine' }] });
  ({ pressed, post } = await send());
  await ui.server.lose(post, { carried: false });
  await ui.server.flush();
  await pressed;
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, F.lost.prepare);
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedhead button.rv-batchlink'), null);
});

// e_a1 (lane L2-L1-depends_on) is deferred in the work folder; the window is on "Deferred".
function deferredWorld() {
  const world = model();
  const row = world.queue.find((item) => item.id === 'e_a1');
  world.deferred.push({ ...row, defer: { note: null, recordedAt: '2026-11-10T01:30:00.123456Z' } });
  world.queue = world.queue.filter((item) => item.id !== 'e_a1');
  return { world, row };
}

// [Save defers] pressed, and its request lost (`carried`: whether the server carried it out).
async function loseSave(ui, carried) {
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  const from = ui.server.calls.length;
  await ui.server.lose(ui.server.posts().at(-1), { carried });
  await ui.server.flush();
  await pressed;
  return ui.server.calls.slice(from);
}

test('after a lost [Save defers] the lane stored with a draft entry decides nothing: the deferred list is read by the lane the server gave for the Edge, and an undefer that never arrived stays in the draft and is not said to be recorded', async (t) => {
  const { world, row } = deferredWorld();
  // The stored entry names a lane the Edge is not in (written by hand, or by another build).
  const storage = memory(draftOf(['e_a1', 'undefer', 1, '', { from: row.from.key, to: row.to.key, lane: 'L3-L2-related_to' }]));
  const ui = await at(t, ['view', 'deferred'], { world, storage });
  const calls = await loseSave(ui, false);
  const read = calls.filter((call) => call.path === '/api/find' && call.params.view === 'deferred' && call.params.pair);
  assert.deepEqual(read.map((call) => [call.params.pair, call.params.type]), [['L2-L1', 'depends_on']], 'the lane of the row this window read, not the stored one');
  assert.deepEqual([kinds(storage), world.deferred.map((item) => item.id)], [[['e_a1', 'undefer']], ['e_a1']], 'the Edge is still deferred, and the undefer is still in the draft');
  assert.deepEqual(ui.page.toasts, [], 'nothing says that it was recorded');
  assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, F.lost.defers);
});

test('an item of a lost [Save defers] whose Edge no answer of this reading showed is asked for itself; when that fails too, or the bound of the check is used up, it could not be compared and stays in the draft', async (t) => {
  // The window is on the queue: the deferred Edge is on no page it read, and its check has not answered.
  let { world, row } = deferredWorld();
  let storage = memory(draftOf(['e_a1', 'undefer', 1, '', namesOf(row)]));
  let ui = mount(t, { project: EDIT, world, storage });
  ui.screen.show();
  await settled();
  for (let round = 0; round < 4; round += 1) for (const call of ui.server.waiting()) await (call.path.startsWith('/api/review/edges/') ? ui.server.fail(call, 'NETWORK') : ui.server.answer(call));
  let calls = await loseSave(ui, false);
  assert.deepEqual(calls.filter((call) => call.path.startsWith('/api/review/edges/')).map((call) => call.path), ['/api/review/edges/e_a1'], 'the Edge is asked for itself, once');
  assert.deepEqual(calls.filter((call) => call.params && call.params.view === 'deferred').map((call) => [call.params.pair, call.params.type]), [['L2-L1', 'depends_on']], 'and its own answer gives the lane');
  assert.deepEqual([kinds(storage), trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent], [[['e_a1', 'undefer']], F.lost.defers]);
  // The Edge cannot be read: nothing is concluded, also not from the stored lane.
  ({ world, row } = deferredWorld());
  storage = memory(draftOf(['e_a1', 'undefer', 1, '', namesOf(row)]));
  ui = mount(t, { project: EDIT, world, storage });
  ui.screen.show();
  await settled();
  for (let round = 0; round < 4; round += 1) for (const call of ui.server.waiting()) await (call.path.startsWith('/api/review/edges/') ? ui.server.fail(call, 'NETWORK') : ui.server.answer(call));
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  const from = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: true });
  for (let round = 0; round < 4; round += 1) for (const call of ui.server.waiting()) await (call.path.startsWith('/api/review/edges/') ? ui.server.fail(call, 'TIMEOUT') : ui.server.answer(call));
  await pressed;
  assert.deepEqual(ui.server.calls.slice(from).filter((call) => call.params && call.params.view === 'deferred'), [], 'no list is read by a lane the server did not give');
  assert.deepEqual([kinds(storage), ui.page.toasts, trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent], [[['e_a1', 'undefer']], [], F.lost.unreachable], 'the page does not know, and says so');
  // What an earlier reading of the model showed counts for nothing after the model was read again.
  ({ world, row } = deferredWorld());
  storage = memory(draftOf(['e_a1', 'undefer', 1, '', namesOf(row)]));
  ui = await opened(t, { project: EDIT, world, storage }); // the check of the draft read the Edge: its lane is known
  ui.screen.reload();
  ui.screen.show();
  await settled();
  for (let round = 0; round < 4; round += 1) for (const call of ui.server.waiting()) await (call.path.startsWith('/api/review/edges/') ? ui.server.fail(call, 'NETWORK') : ui.server.answer(call));
  calls = await loseSave(ui, false);
  assert.deepEqual(calls.filter((call) => call.path.startsWith('/api/review/edges/')).map((call) => call.path), ['/api/review/edges/e_a1'], 'the lane is asked for again in the new reading');
  // More drafted defers than the check asks about, none of them on a page that was read: the check of the
  // first reading asked about fifty, the reading after the lost answer asks about fifty more, and no more.
  world = model();
  const ids = Array.from({ length: 110 }, (_, index) => `e_x${String(index).padStart(3, '0')}`);
  world.others = ids.map((id) => ({ ...world.queue[4], id })); // Edges of the model that are on no list of this window
  storage = memory(draftOf(...ids.map((id) => [id, 'defer', 1, '', { lane: 'L3-L2-related_to' }])));
  ui = await opened(t, { project: EDIT, world, storage });
  assert.equal(ui.server.calls.filter((call) => call.path.startsWith('/api/review/edges/')).length, CHECK_DEFERS);
  calls = await loseSave(ui, false);
  assert.equal(calls.filter((call) => call.path.startsWith('/api/review/edges/')).length, CHECK_DEFERS, 'the bound of the check of a reading holds here too');
  const said = trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent;
  assert.equal(said, [F.lost.defersSome(0, 100), F.lost.defersUnknown(10)].join(' '), 'a hundred were compared by the lane their own answer gave; ten could not be, whatever their stored lane says');
  assert.equal(stored(storage).length, 110);
});

test('a lost [Save defers] of an undefer is said in words about what was recorded, in both languages: never that a defer is or is not in force', async (t) => {
  const { world } = deferredWorld();
  const storage = memory();
  const ui = await at(t, ['view', 'deferred'], { world, storage });
  await ui.toggle('e_a1', 'undefer').click();
  // The request never arrived: the Edge is still deferred.
  await loseSave(ui, false);
  const { refused } = trayOf(ui);
  assert.deepEqual([world.deferred.length, kinds(storage)], [1, [['e_a1', 'undefer']]]);
  assert.deepEqual([refused.querySelector('.rv-refusedtitle').textContent, refused.querySelector('.rv-refusedwhy').textContent], [F.lost.title, F.lost.defers]);
  // The second press was carried out, and its answer was lost too: the Edge is back in the queue.
  await loseSave(ui, true);
  assert.deepEqual([world.deferred.length, kinds(storage), refused.hidden], [0, [], true]);
  assert.deepEqual(ui.page.toasts.at(-1), [F.lost.defersSaved(1), 'info']);
  for (const strings of [S, KO]) {
    const L = strings.review.refused.lost;
    for (const text of [L.defers, L.defersSaved(1), L.defersSaved(3), L.defersSome(1, 2), L.defersSome(2, 1)]) {
      assert.equal(/in force|효력|\bdefers?\b|보류/.test(text), false, `an undefer is a record too: "${text}" must hold for it`);
    }
    assert.match(L.defersSaved(3), /3/);
    assert.match(L.defersSome(4, 7), /4.*7/);
  }
});

test('an answer that began as a success and whose body could not be read is no answer: the work folder is read again and the page says what is there, never that nothing was written', async (t) => {
  // [Prepare batch]: the batch was written and the 200 was cut off.
  let { world, storage, ui, send } = await prepareSent(t, { note: 'kept' });
  let { pressed, post } = await send();
  let from = ui.server.calls.length;
  await ui.server.lose(post, { carried: true, how: 200 });
  await ui.server.flush();
  await pressed;
  assert.ok(since(ui, from).includes('GET /api/review/sessions'), 'the list of batches is read before anything is said');
  assert.deepEqual(ui.page.toasts.at(-1), [F.lost.prepared(world.sessions[0].hash8), 'info']);
  assert.deepEqual([stored(storage), cardOn(ui).dataset.session, trayOf(ui).refused.hidden], [[], world.sessions[0].id, true]);
  // The same answer when nothing was written: "No answer came", and not "was not prepared".
  ({ world, storage, ui, send } = await prepareSent(t));
  ({ pressed, post } = await send());
  await ui.server.lose(post, { carried: false, how: 200 });
  await ui.server.flush();
  await pressed;
  let { refused } = trayOf(ui);
  assert.deepEqual([refused.querySelector('.rv-refusedtitle').textContent, refused.querySelector('.rv-refusedwhy').textContent], [F.lost.title, F.lost.prepare]);
  assert.equal(refused.textContent.includes(F.title.prepare), false);
  assert.equal(refused.querySelector('.rv-said'), null, 'no "HTTP 200" is shown as if the server had said it');
  // [Save defers].
  storage = memory(draftOf(['e_a1', 'defer', 1, 'later']));
  ui = await opened(t, { project: EDIT, storage });
  pressed = press(ui, trayOf(ui).save);
  await settled();
  await ui.server.lose(ui.server.posts()[0], { carried: true, how: 200 });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([stored(storage), ui.page.toasts, trayOf(ui).refused.hidden], [[], [[F.lost.defersSaved(1), 'info']], true]);
  // [Abandon].
  world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  ui = await at(t, ['batch', batch.id], { world });
  await cardOn(ui).querySelector('button.rv-abandon').click();
  pressed = press(ui, cardOn(ui).querySelector('button.rv-abandonyes'));
  await settled();
  from = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: true, how: 200 });
  await ui.server.flush();
  await pressed;
  assert.ok(since(ui, from).includes(`GET /api/review/sessions/${batch.id}`), 'the card is read again');
  assert.deepEqual([cardOn(ui).dataset.state, cardOn(ui).querySelector('.rv-cardnotice'), ui.page.toasts.at(-1)], ['abandoned', null, [F.lost.abandoned, 'info']]);
});

// --- the note field ------------------------------------------------------------------------------------------
test('text that does not fit is taken out where it was put in: a full note keeps what it held, and the caret is said for the fitted text', () => {
  const full = `${'a'.repeat(245)}${'b'.repeat(244)}Z`;
  assert.equal(Array.from(full).length, NOTE_CHARS);
  // One character typed after the 245th, and two pasted there.
  assert.deepEqual(noteFitAt(`${full.slice(0, 245)}1${full.slice(245)}`, 246), { text: full, removed: 0, cut: 1, caret: 245 });
  assert.deepEqual(noteFitAt(`${full.slice(0, 245)}12${full.slice(245)}`, 247), { text: full, removed: 0, cut: 2, caret: 245 });
  // A paste that fits in part: what fits stays where it was put, the rest of the paste goes, the note's own end stays.
  const short = full.slice(0, 245) + full.slice(248); // three characters of room
  assert.deepEqual(noteFitAt(`${short.slice(0, 100)}12345${short.slice(100)}`, 105), { text: `${short.slice(0, 100)}123${short.slice(100)}`, removed: 0, cut: 2, caret: 103 });
  // At the end it is the cut of noteFit, and without a caret too.
  for (const caret of [495, undefined, null, -1, 9999]) {
    assert.deepEqual(noteFitAt(`${full}12345`, caret), { ...noteFit(`${full}12345`), caret: NOTE_CHARS }, String(caret));
  }
  // Characters a note cannot hold go wherever they stand, and the caret follows the text before it.
  assert.deepEqual(noteFitAt('ab\ud800cd\udc00', 3), { text: 'abcd', removed: 2, cut: 0, caret: 2 });
  assert.deepEqual(noteFitAt('abcd', 2), { text: 'abcd', removed: 0, cut: 0, caret: 2 });
  // Characters are counted as the server counts them, the caret as a field counts it.
  const faces = '\u{1f600}'.repeat(NOTE_CHARS);
  assert.deepEqual(noteFitAt(`${faces.slice(0, 4)}\u{1f601}${faces.slice(4)}`, 6), { text: faces, removed: 0, cut: 1, caret: 4 });
  // Less stands before the caret than does not fit (text dropped behind the caret): the rest goes off the end.
  assert.deepEqual(noteFitAt(`1${full}23`, 1), { text: full.slice(0, NOTE_CHARS), removed: 0, cut: 3, caret: 0 });
  assert.deepEqual(noteFitAt(undefined, 3), { text: '', removed: 0, cut: 0, caret: 0 });
});

// The selected row has a decision whose note is `text`; `put(at, text)` puts text into the field as a browser does.
async function noteOf(t, text) {
  const storage = memory(draftOf(['e_a1', 'confirm', 1, text]));
  const ui = await opened(t, { project: EDIT, storage });
  await ui.row('e_a1').querySelector('.rv-open').click();
  const { note, noteSaid } = trayOf(ui);
  note.focus();
  // What stands in the field from `from` to `to` is replaced by `put`, and the caret stands behind it.
  const put = (from, to, text_, fields) => {
    note.value = note.value.slice(0, from) + text_ + note.value.slice(to);
    note.setSelectionRange(from + text_.length);
    return note.fire('input', fields);
  };
  return { ui, storage, note, noteSaid, put, kept: () => stored(storage)[0].note };
}

test('typing in the middle of a full note changes nothing of it: the characters that do not fit are the ones just typed, the caret stays where the person types, and the line says how many did not fit', async (t) => {
  const full = `${'a'.repeat(245)}${'b'.repeat(244)}Z`;
  const { note, noteSaid, put, kept } = await noteOf(t, full);
  assert.equal(note.value, full);
  await put(245, 245, '1');
  assert.deepEqual([note.value, kept(), note.selectionStart, note.selectionEnd], [full, full, 245, 245], 'the "Z" at the end is still there, and the caret has not gone to the end');
  assert.equal(noteSaid.textContent, S.review.noteFitted(0, 1, NOTE_CHARS));
  await put(245, 245, '2');
  assert.deepEqual([note.value, kept(), note.selectionEnd], [full, full, 245]);
  await put(245, 245, 'pasted');
  assert.deepEqual([note.value, kept(), note.selectionEnd, noteSaid.textContent], [full, full, 245, S.review.noteFitted(0, 6, NOTE_CHARS)]);
  // A character that fits goes in where it is typed, and the line goes.
  await put(100, 101, '');
  await put(245, 245, 'x');
  assert.deepEqual([note.value, kept(), note.selectionEnd, noteSaid.textContent], [`${full.slice(0, 100)}${full.slice(101, 246)}x${full.slice(246)}`, note.value, 246, '']);
  for (const strings of [S, KO]) {
    assert.match(strings.review.noteFitted(0, 2, 490), /2/);
    assert.equal(/last|cut off|뒤쪽|잘랐/.test(strings.review.noteFitted(0, 2, 490)), false, 'the line does not say that the end of the note was cut');
  }
});

test('while an IME puts a syllable together in the note field the page does not write the field: a full note loses nothing and no lone jamo is left behind, and below the limit the syllables arrive whole', async (t) => {
  const full = `${'a'.repeat(245)}${'b'.repeat(244)}Z`;
  // The order of Chromium: the last input of the syllable, then compositionend.
  let { ui, note, noteSaid, put, kept } = await noteOf(t, full);
  await note.fire('compositionstart');
  for (const [from, to, jamo] of [[245, 245, 'ㅎ'], [245, 246, '하'], [245, 246, '한']]) {
    await put(from, to, jamo, { isComposing: true });
    ui.screen.redraw(); // (an answer that arrives meanwhile draws the tray again)
    assert.deepEqual([note.value, note.selectionEnd, kept()], [`${full.slice(0, 245)}${jamo}${full.slice(245)}`, 246, full], 'the field is as the IME left it, and the note is as it was');
  }
  await note.fire('compositionend');
  assert.deepEqual([note.value, kept(), note.selectionEnd, noteSaid.textContent], [full, full, 245, S.review.noteFitted(0, 1, NOTE_CHARS)], 'the syllable did not fit: it is taken out whole, where it stood');
  // The order of Firefox: compositionend, then an input that is no longer composing.
  ({ ui, note, noteSaid, put, kept } = await noteOf(t, full));
  await note.fire('compositionstart');
  await put(245, 245, 'ㅎ', { isComposing: true });
  await put(245, 246, '한', { isComposing: true });
  await note.fire('compositionend');
  await note.fire('input', { isComposing: false });
  assert.deepEqual([note.value, kept(), note.selectionEnd], [full, full, 245]);
  // An input that says it is composing, without a compositionstart before it, is left alone too; and so
  // is one between compositionstart and compositionend that does not say so.
  ({ ui, note, noteSaid, put, kept } = await noteOf(t, full));
  await put(245, 245, 'ㅎ', { isComposing: true });
  assert.deepEqual([note.value.length, kept()], [NOTE_CHARS + 1, full]);
  ({ ui, note, noteSaid, put, kept } = await noteOf(t, full));
  await note.fire('compositionstart');
  await put(245, 245, 'ㅎ');
  assert.deepEqual([note.value.length, kept()], [NOTE_CHARS + 1, full]);
  await note.fire('compositionend');
  assert.deepEqual([note.value, kept()], [full, full]);
  // Below the limit: each state of the syllable is the note meanwhile, and the field is never written.
  ({ ui, note, noteSaid, put, kept } = await noteOf(t, 'ab'));
  await note.fire('compositionstart');
  await put(1, 1, 'ㅎ', { isComposing: true });
  await put(1, 2, '한', { isComposing: true });
  assert.deepEqual([note.value, kept(), note.selectionEnd], ['a한b', 'a한b', 2]);
  await note.fire('compositionend');
  await note.fire('compositionstart');
  await put(2, 2, 'ㄱ', { isComposing: true });
  await put(2, 3, '글', { isComposing: true });
  await note.fire('compositionend');
  assert.deepEqual([note.value, kept(), note.selectionEnd, noteSaid.textContent], ['a한글b', 'a한글b', 3, '']);
  // The field lost the keyboard in the middle of a syllable: the next text is fitted as any other.
  ({ ui, note, noteSaid, put, kept } = await noteOf(t, full));
  await note.fire('compositionstart');
  await note.fire('blur');
  await put(245, 245, '1');
  assert.deepEqual([note.value, kept(), note.selectionEnd], [full, full, 245]);
});

// --- the keyboard --------------------------------------------------------------------------------------------
test('the button that unfolds the notes of the tray hands the keyboard on when it is hidden under it: to the selected row, else to the centre, never to the page body', async (t) => {
  // The viewer unfolded the notes in "In batches" and goes back to a list whose rows can be decided.
  let ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'])) });
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  let { unfold } = trayOf(ui);
  unfold.focus();
  await unfold.click();
  assert.deepEqual([unfold.hidden, focusOn(unfold)], [false, true]);
  ui.screen.pick({ kind: 'view', view: 'queue' });
  await ui.server.flush();
  assert.equal(unfold.hidden, true);
  assert.notEqual(focused(), globalThis.document.body, 'the keyboard is not left on a button that is hidden');
  assert.ok(focusOn(ui.root.querySelector('.rv-center')) || focusOn(ui.row(ui.screen.selected).querySelector('.rv-open')));
  // Another window of the profile empties the draft while the button has the keyboard: no note is left to unfold.
  const browser = browserData(draftOf(['e_a1', 'confirm']));
  ui = await opened(t, { project: EDIT, storage: browser.open() });
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  ({ unfold } = trayOf(ui));
  unfold.focus();
  browser.open().removeItem(KEY); // the other window
  await ui.server.flush();
  assert.equal(unfold.hidden, true);
  assert.notEqual(focused(), globalThis.document.body);
});

// --- the links of the tray -----------------------------------------------------------------------------------
const finds = (ui, from = 0) => ui.server.calls.slice(from).filter((call) => call.path === '/api/find');
const rowLink = (box, edgeId) => linesOf(box).find((line) => line.dataset.edge === edgeId).querySelector('button.rv-rowlink');

test('a link of the tray whose row lies beyond the pages it turns says what was searched and that the Edge may be further on: the viewer stands on the last page searched, and its pager goes on from there', async (t) => {
  const world = model();
  const rows = Array.from({ length: 2300 }, (_, index) => edgeRow(`e_z${String(index).padStart(4, '0')}`, FLOW_D, HUB2));
  world.queue.push(...rows);
  world.lanes[1] = { ...world.lanes[1], suggested: 2301, remaining: 2301 };
  const last = rows.at(-1); // on page 47 of its lane
  last.revision = 2; // the draft saw revision 1: "to check again"
  const ui = await opened(t, { world, project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'], [last.id, 'confirm', 1, '', namesOf(last)])) });
  const from = ui.server.calls.length;
  await rowLink(trayOf(ui).check, last.id).click();
  for (let round = 0; round < 60 && ui.server.waiting().length; round += 1) await ui.server.flush();
  assert.deepEqual(finds(ui, from).map((call) => call.params.offset), Array.from({ length: SEEK_PAGES + 1 }, (_, index) => index * PAGE), 'the first page and forty more, no further');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.seekBound(SEEK_PAGES + 1, (SEEK_PAGES + 1) * PAGE, 2301), 'info']);
  assert.equal(ui.row(last.id), undefined);
  const pager = ui.root.querySelector('.rv-pager');
  assert.equal(pager.hidden, false);
  assert.ok(pager.textContent.includes(S.review.pageOf(41, 47)), 'the last page searched is on screen');
  // The pager goes on by hand from there: one page per press, and the search does not start again by itself.
  const before = ui.server.calls.length;
  await pager.querySelectorAll('button').at(-1).click();
  for (let round = 0; round < 5 && ui.server.waiting().length; round += 1) await ui.server.flush();
  assert.deepEqual(finds(ui, before).map((call) => call.params.offset), [(SEEK_PAGES + 1) * PAGE]);
  assert.ok(pager.textContent.includes(S.review.pageOf(42, 47)));
  for (const strings of [S, KO]) {
    const said = strings.review.seekBound(41, 2050, 2301);
    assert.ok(['41', '2050', '2301'].every((number) => said.includes(number)), said);
    assert.notEqual(said, strings.review.seekMiss);
  }
});

// A lane of 120 more rows, two of them changed since the draft saw them (rows 4 and 111: the first and the third page).
async function longLane(t, hash = '#review/pair/L2-L1/depends_on') {
  const world = model();
  const ids = Array.from({ length: 120 }, (_, index) => `e_p${String(index).padStart(3, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2, id === 'e_p110' || id === 'e_p003' ? { revision: 2 } : {})));
  const names = { from: 'UX-002', to: 'BIZ-002', lane: 'L3-L1-depends_on' };
  const ui = await at(t, hash.split('/').slice(1), { world, storage: memory(draftOf(['e_p110', 'confirm', 1, '', names], ['e_p003', 'reject', 1, '', names])) });
  assert.equal(linesOf(trayOf(ui).check).length, 2);
  return { world, ui };
}

test('a link of the tray to a row that is on the page shown moves nowhere: the row is selected where it stands, and nothing is read', async (t) => {
  const { ui } = await longLane(t, '#review/pair/L3-L1/depends_on');
  assert.ok(ui.row('e_p003'));
  const [calls, hash, pushed] = [ui.server.calls.length, ui.nav.hash, ui.nav.pushed.length];
  await rowLink(trayOf(ui).check, 'e_p003').click();
  await ui.server.flush();
  assert.deepEqual(ui.server.calls.slice(calls).map((call) => call.path), ['/api/review/edges/e_p003'], 'the evidence of the row that is selected now; no list, and no numbers');
  assert.deepEqual([ui.nav.hash, ui.nav.pushed.length], [hash, pushed], 'and no new entry in the history');
  assert.equal(ui.screen.selected, 'e_p003');
  assert.ok(focusOn(ui.row('e_p003').querySelector('.rv-open')));
});

test('the search of a link ends when the list it was started in is not the one on screen any more: no page of another list is turned for it, and nothing is said of a row there', async (t) => {
  const { world, ui } = await longLane(t);
  // Somebody decided the whole lane in a terminal: the numbers the page reads with the move do not have it any more.
  world.queue = world.queue.filter((row) => row.lane !== 'L3-L1-depends_on');
  world.lanes = world.lanes.filter((item) => item.id !== 'L3-L1-depends_on');
  const [from, toasts] = [ui.server.calls.length, ui.page.toasts.length];
  await rowLink(trayOf(ui).check, 'e_p110').click();
  await settled();
  await ui.server.answer(ui.server.waiting('/api/review/summary')[0]); // the numbers answer before the list of the lane
  assert.notEqual(ui.nav.hash, '#review/pair/L3-L1/depends_on', 'the lane is gone: the page shows the nearest list that is there');
  for (let round = 0; round < 5 && ui.server.waiting().length; round += 1) await ui.server.flush();
  const said = ui.page.toasts.slice(toasts).map(([text]) => text);
  assert.equal(said.includes(S.review.seekMiss), false, 'the row was looked for in the lane, not in the list the page fell back to');
  assert.equal(said.some((text) => text === S.review.seekBound(1, 0, 0)), false);
  assert.equal(ui.screen.seek, null);
  assert.ok(finds(ui, from).length <= 2, 'the list of the lane and the list shown in its place');
});

test('the link of a drafted decision whose Edge a batch holds opens "In batches" with its row selected', async (t) => {
  const { ui } = await heldElsewhere(t);
  await rowLink(trayOf(ui).refused, 'e_a1').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.equal(ui.screen.selected, 'e_a1');
});

test('the link of a drafted reopen opens the rejected list with its row selected', async (t) => {
  const world = model();
  world.rejected[0].revision = 2; // changed since the draft saw it: it is listed "to check again"
  const ui = await opened(t, { world, project: EDIT, storage: memory(draftOf(['e_r1', 'reopen', 1, '', namesOf(world.rejected[0])])) });
  await rowLink(trayOf(ui).check, 'e_r1').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/rejected');
  assert.equal(ui.screen.selected, 'e_r1');
});

test('the link of a drafted undefer opens the deferred list with its row selected', async (t) => {
  const { world, row } = deferredWorld();
  world.deferred[0].revision = 2;
  const ui = await opened(t, { world, project: EDIT, storage: memory(draftOf(['e_a1', 'undefer', 1, '', namesOf(row)])) });
  await rowLink(trayOf(ui).check, 'e_a1').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/deferred');
  assert.equal(ui.screen.selected, 'e_a1');
});

test('[Defer the whole lane] stores each defer with the names of its row: the keys of its two Nodes and its lane', async (t) => {
  const ui = await at(t, ['pair', 'L3-L2', 'related_to'], { storage: memory() });
  const whole = ui.root.querySelector('button.rv-deferlane').click();
  await ui.server.flush();
  await whole;
  assert.deepEqual(storedWhole(ui.storage).map(({ edgeId, decision, from, to, lane }) => [edgeId, decision, from, to, lane]),
    [['e_f6', 'defer', 'UX-001', 'PRD-001', 'L3-L2-related_to'], ['e_e5', 'defer', 'UX-002', 'PRD-001', 'L3-L2-related_to']]);
});

// --- two windows of one profile ------------------------------------------------------------------------------
// Two windows over one storage and one work folder, both on `parts` of the tab.
async function twoWindows(t, parts = [], initial = {}) {
  const world = model();
  const browser = browserData(initial);
  const a = await at(t, parts, { world, storage: browser.open() });
  const b = await at(t, parts, { world, storage: browser.open() });
  return { world, browser, a, b };
}
// What a window asked the server for since `from`, without the evidence of the row its cursor rests on (that is no read of the work folder).
const asked = (ui, from) => ui.server.calls.slice(from).filter((call) => !call.path.startsWith('/api/review/edges/'))
  .map((call) => `${call.method} ${call.path}${call.params && call.params.view ? ` ${call.params.view}` : ''}`);
// A second of the stand-in's time in both windows: every timer that waits fires, and what it asks for is answered.
async function second(...windows) {
  for (const ui of windows) ui.timers.run();
  for (const ui of windows) await ui.server.flush();
}

test('a batch prepared in another window of the profile is a change of the work folder here: the numbers and the list on screen are read again, once each, and the two windows do not set each other off', async (t) => {
  const { a, b } = await twoWindows(t);
  // A decision that enters the draft, and a note, cost the other window nothing.
  let from = b.server.calls.length;
  await a.toggle('e_a1', 'confirm').click();
  trayOf(a).note.value = 'checked';
  await trayOf(a).note.fire('input');
  await second(a, b);
  assert.deepEqual([b.pressed('e_a1'), asked(b, from)], [['confirm'], []], 'the other window shows the decision and reads nothing for it');
  // [Prepare batch] in the first window.
  const writes = [];
  const set = b.storage.setItem;
  b.storage.setItem = (key, value) => { writes.push(key); set(key, value); };
  from = b.server.calls.length;
  let pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  let mine = a.server.calls.length;
  await b.server.flush();
  assert.deepEqual(asked(b, from).sort(), ['GET /api/find queue', 'GET /api/review/summary'], 'one read of the numbers and one of the list on screen');
  assert.equal(b.ids().includes('e_a1'), false, 'the row whose Edge the batch holds is not offered for a decision any more');
  assert.equal(countOf(b, 'batched'), '1');
  // Six seconds later neither window has asked for anything more, and the second wrote nothing to the storage.
  for (let tick = 0; tick < 6; tick += 1) await second(a, b);
  assert.deepEqual([asked(a, mine), asked(b, from).length, writes], [[], 2, []]);
  // With a decision left in the draft the reading asks, as every reading does, which Edges the batches hold: once.
  await b.toggle('e_b2', 'defer').click();
  await a.toggle('e_c3', 'confirm').click();
  writes.length = 0; // (the defer was this window's own decision)
  from = b.server.calls.length;
  pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  mine = a.server.calls.length;
  await b.server.flush();
  assert.deepEqual(asked(b, from).sort(), ['GET /api/find batched', 'GET /api/find queue', 'GET /api/review/summary']);
  assert.deepEqual([b.ids().includes('e_c3'), b.pressed('e_b2'), countOf(b, 'batched')], [false, ['defer'], '2']);
  for (let tick = 0; tick < 6; tick += 1) await second(a, b);
  assert.deepEqual([asked(a, mine), asked(b, from).length, writes], [[], 3, []]);
});

test('the same event with "In batches" on screen reads the list of batches too, and the new batch is listed; the list stands under the numbers that were read with it', async (t) => {
  const { world, a, b } = await twoWindows(t, ['view', 'batched']);
  prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  for (const ui of [a, b]) { ui.screen.reload(); await ui.server.flush(); }
  a.screen.pick({ kind: 'view', view: 'queue' });
  await a.server.flush();
  await a.toggle('e_a1', 'confirm').click();
  const from = b.server.calls.length;
  const pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  await b.server.flush();
  assert.deepEqual(asked(b, from).sort(), ['GET /api/find batched', 'GET /api/review/sessions', 'GET /api/review/summary']);
  assert.deepEqual(b.root.querySelectorAll('button.rv-session').map((line) => line.dataset.session).sort(), world.sessions.map((card) => card.id).sort(), 'both batches are listed');
  assert.deepEqual([b.ids().sort(), countOf(b, 'batched')], [['e_a1', 'e_d4'], '2']);
});

test('the list that is read again after another window prepared a batch keeps the selected row, the note that is being typed and the keyboard; a row that left with the keyboard hands it to the list', async (t) => {
  // The keyboard is in the note of a defer; the other window prepares the confirm of another row.
  let { a, b } = await twoWindows(t);
  await a.toggle('e_a1', 'confirm').click();
  await b.toggle('e_b2', 'defer').click();
  const { note } = trayOf(b);
  note.focus();
  note.value = 'still thinking';
  await note.fire('input');
  let pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  await b.server.flush();
  assert.deepEqual([b.screen.selected, note.value, focusOn(note), b.ids().includes('e_a1')], ['e_b2', 'still thinking', true, false]);
  assert.deepEqual(stored(b.storage), [{ edgeId: 'e_b2', decision: 'defer', revision: 1, note: 'still thinking' }]);
  // The keyboard is on the row whose Edge the other window's batch takes.
  ({ a, b } = await twoWindows(t));
  await b.toggle('e_a1', 'confirm').click();
  b.row('e_a1').querySelector('.rv-open').focus();
  pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  await b.server.flush();
  assert.equal(b.ids().includes('e_a1'), false);
  assert.notEqual(focused(), globalThis.document.body, 'the keyboard is not left on a row that is gone');
  assert.ok(b.screen.listBox.contains(focused()) || focusOn(b.screen.listBox));
});

// --- what an answer or the storage may hold, taken only in the shape the page knows --------------------------
test('a refusal marks a note as refused only when the answer names the field "note" of an item of the list that was sent', () => {
  const error = (at) => ({ code: 'INVALID_INPUT', status: 400, message: 'm', details: { code: 'INVALID_INPUT', message: 'm', at } });
  const marked = (kind, at) => { const refused = refusalOf(kind, error(at), ['e_1', 'e_2']); return [refused.at, refused.noteOf]; };
  assert.deepEqual(marked('prepare', { list: 'decisions', index: 1, field: 'note' }), [{ list: 'decisions', index: 1, field: 'note' }, 'e_2']);
  assert.deepEqual(marked('defers', { list: 'items', index: 0, field: 'note' }), [{ list: 'items', index: 0, field: 'note' }, 'e_1']);
  for (const at of [{ list: 'decisions', index: 1, field: 'revision' }, { list: 'decisions', index: 1 }, { list: 'items', index: 1, field: 'note' }, { list: 'decisions', index: '1', field: 'note' },
    { index: 1, field: 'note' }, 'decisions[1].note', null]) {
    assert.deepEqual(marked('prepare', at), [null, null], JSON.stringify(at));
  }
});

test('the batches that wait on a cycle are named only where the answer gives an Edge and a batch for them: an item of another shape is left out, and the words are still drawn', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const waiting = [null, 'e_x', { edgeId: 7, sessionId: 's_1' }, { edgeId: 'e_only' }, { sessionId: 's_only' }, { edgeId: 'e_w', sessionId: '20261110T013000Z-1a2b3c4d', sessionState: 'open' }];
  const cycle = { nodeIds: ['n_1', 'n_2', 'n_1'], nodeKeys: ['A-1', 'B-2', 'A-1'], edgeIds: ['e_x', 'e_w'], waiting };
  const words = blockedWords({ edgeId: 'e_x', reason: 'cycle', cycle }).flat(Infinity).filter((part) => part && part.className === 'rv-waiting');
  assert.deepEqual(words.map((part) => [part.dataset.edge, part.dataset.session]), [['e_w', '20261110T013000Z-1a2b3c4d']]);
  const refused = refusalOf('prepare', { code: 'REVIEW_BLOCKED', status: 409, message: 'm', details: { code: 'REVIEW_BLOCKED', blocked: [], cycle } });
  assert.deepEqual(refused.cycle.waiting, [{ edgeId: 'e_w', sessionId: '20261110T013000Z-1a2b3c4d', sessionState: 'open' }]);
});

test('the way of a cycle is written by the keys of its Nodes only when the answer has a key for every Node; else by their IDs, never by a part of each', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const way = (cycle) => { const el = cycleWay({ edgeIds: [], ...cycle }); return [el.textContent.trim(), el.querySelectorAll('.key').length, el.querySelectorAll('code').length]; };
  assert.deepEqual(way({ nodeIds: ['n_1', 'n_2', 'n_1'], nodeKeys: ['A-1', 'B-2', 'A-1'] }), ['A-1 → B-2 → A-1', 3, 0]);
  assert.deepEqual(way({ nodeIds: ['n_1', 'n_2', 'n_1'], nodeKeys: ['A-1'] }), ['n_1 → n_2 → n_1', 0, 3], 'fewer keys than Nodes: the IDs, which are whole');
  assert.deepEqual(way({ nodeIds: ['n_1', 'n_2', 'n_1'], nodeKeys: [] }), ['n_1 → n_2 → n_1', 0, 3]);
});

test('a stored draft entry is taken only with a revision an Edge can have: a whole number from 1', () => {
  const entries = [{ edgeId: 'e_a1', decision: 'confirm', revision: 0, note: '' }, { edgeId: 'e_b2', decision: 'reject', revision: -1, note: '' }, { edgeId: 'e_c3', decision: 'defer', revision: 1.5, note: '' },
    { edgeId: 'e_d4', decision: 'confirm', revision: '1', note: '' }, { edgeId: 'e_e5', decision: 'confirm', note: '' }, { edgeId: 'e_f6', decision: 'confirm', revision: 1, note: 'kept' }];
  const storage = memory({ k: JSON.stringify({ version: 1, entries }) });
  assert.deepEqual([...draftRead(storage, 'k').values()], [{ edgeId: 'e_f6', decision: 'confirm', revision: 1, note: 'kept' }]);
});

test('what is stored of the batch being replaced is checked and capped when it is read: Edge ids, the short hash, and what the batch holds', () => {
  const id = '20261110T013000Z-1a2b3c4d';
  const read = (replaces) => draftReplaces(memory({ k: JSON.stringify({ version: 1, entries: [], replaces }) }), 'k');
  assert.deepEqual(read({ id, edgeIds: ['e_a1', 7, null, '<img src=x>', 'e_b2', {}, 'ab'] }), { id, edgeIds: ['e_a1', 'e_b2'], leftOut: [] });
  const many = Array.from({ length: STORED_MAX + 50 }, (_, index) => `e_n${index}`);
  assert.deepEqual(read({ id, edgeIds: many }).edgeIds, many.slice(0, STORED_MAX));
  // The short hash is eight hex digits or it is not kept (it is put into a sentence).
  assert.deepEqual([read({ id, edgeIds: ['e_a1'], hash8: '1a2b3c4d' }).hash8, read({ id, edgeIds: ['e_a1'], hash8: '<b>x</b>' }).hash8, read({ id, edgeIds: ['e_a1'], hash8: '1A2B3C4D' }).hash8,
    read({ id, edgeIds: ['e_a1'], hash8: 12345678 }).hash8], ['1a2b3c4d', undefined, undefined, undefined]);
  // What the batch holds: a decision of a batch on an Edge, with a whole revision and a note a note can hold.
  const holds = [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'as\ud800 prepared', extra: 'dropped' }, { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' },
    { edgeId: 5, decision: 'confirm', revision: 1 }, null, 'e_c3', { edgeId: 'e_c3', decision: 'reject', revision: '1' }, { edgeId: 'e_d4', decision: 'reopen', revision: 2 }];
  assert.deepEqual(read({ id, edgeIds: ['e_a1'], holds }).holds, [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'as prepared' }, { edgeId: 'e_d4', decision: 'reopen', revision: 2, note: '' }]);
  assert.equal(read({ id, edgeIds: ['e_a1'], holds: many.map((edgeId) => ({ edgeId, decision: 'confirm', revision: 1, note: '' })) }).holds.length, STORED_MAX);
  assert.equal('holds' in read({ id, edgeIds: ['e_a1'], holds: 'all' }), false);
  // No batch id that could be one, or no list of Edges: nothing is being replaced.
  assert.deepEqual([read({ id: '../x', edgeIds: [] }), read({ id, edgeIds: 'e_a1' }), read(null)], [null, null, null]);
});

// --- the numbers, the lists of the tray, the fold ----------------------------------------------------------------
test('reading the numbers again fails: the numbers that are on screen stay, and the page is told that a read failed', async (t) => {
  const ui = await opened(t, { project: EDIT });
  const numbers = () => [countOf(ui, 'queue'), countOf(ui, 'rejected'), ui.root.querySelectorAll('.rv-laneleft').map((left) => left.textContent)];
  const before = numbers();
  assert.ok(before[2].length > 1);
  ui.screen.pick({ kind: 'view', view: 'rejected' }); // a move reads the numbers again
  await settled();
  await ui.server.fail(ui.server.waiting('/api/review/summary')[0], 'NETWORK');
  await ui.server.flush();
  assert.deepEqual(numbers(), before, 'they were read in this reading: a failed read takes nothing from the screen');
  assert.deepEqual([ui.page.failures, ui.screen.countFailure, ui.ids()], [['NETWORK'], null, ['e_r1']]);
});

test('with "In batches" on screen from the start the list is the reading of the held Edges: the batched list is asked for once, not a second time for the draft', async (t) => {
  const world = model();
  prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['view', 'batched'], { world, storage: memory(draftOf(['e_a1', 'confirm'], ['e_d4', 'reject'])) });
  assert.equal(finds(ui).filter((call) => call.params.view === 'batched').length, 1);
  assert.equal(ui.screen.standing('e_d4'), 'held');
});

test('an Edge the page knows to be in a batch is not asked about by the check of the draft, also when the pages it read of the batched list did not show it', async (t) => {
  // Five batches of fifty: more Edges in batches than the page reads of that list for a draft.
  const world = model();
  const ids = Array.from({ length: 5 * 50 }, (_, index) => `e_h${String(index).padStart(3, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2)));
  for (let first = 0; first < ids.length; first += 50) prepareIn(world, { decisions: ids.slice(first, first + 50).map((edgeId) => ({ edgeId, decision: 'confirm', revision: 1 })) });
  const far = world.batched.at(-1); // the last row of the batched list: beyond the pages that are read
  const ui = await at(t, ['batch', far.session.id], { world, storage: memory(draftOf([far.id, 'reject'], ['e_x01', 'confirm'])) });
  assert.equal(finds(ui).filter((call) => call.params.view === 'batched').length, HELD_PAGES, 'the batched list is read as far as its bound');
  assert.equal(ui.screen.standing(far.id), 'held', 'the card says that its batch holds the Edge');
  // (e_x01 is on no list: the check asks about it, so the check did run.)
  assert.deepEqual(ui.server.calls.filter((call) => call.path.startsWith('/api/review/edges/')).map((call) => call.path), ['/api/review/edges/e_x01']);
});

test('a refusal about a note goes when the decision that note belonged to is changed or taken back', async (t) => {
  for (const next of ['reject', 'confirm']) { // another decision; the same button again takes the decision back
    const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'a note the server does not take'])) });
    const { prepare, refused } = trayOf(ui);
    const pressed = press(ui, prepare);
    await settled();
    await ui.server.refuse(ui.server.posts()[0], like(errorSample('a note that is refused').body.error, { at: { list: 'decisions', index: 0, field: 'note' } }), 400);
    await pressed;
    await ui.server.flush();
    assert.deepEqual([refused.hidden, ui.row('e_a1').querySelector('.rv-rowblocked').hidden], [false, false]);
    await ui.toggle('e_a1', next).click();
    assert.deepEqual([refused.hidden, ui.row('e_a1').querySelector('.rv-rowblocked').hidden], [true, true], next);
  }
});

// A refusal that names `count` Edges of the draft, each held by a batch of somebody else.
async function refusedLines(t, count) {
  const world = model();
  const ids = ['e_a1', 'e_b2', 'e_c3', 'e_d4', 'e_f6', 'e_e5'].slice(0, count);
  const ui = await opened(t, { world, project: EDIT, storage: memory(draftOf(...ids.map((id) => [id, 'confirm']))) });
  const theirs = prepareIn(world, { decisions: ids.map((edgeId) => ({ edgeId, decision: 'reject', revision: 1 })) });
  const pressed = press(ui, trayOf(ui).prepare);
  await ui.server.flush();
  await pressed;
  return { world, ui, ids, theirs, refused: trayOf(ui).refused };
}

test('a list of the tray with one line has no "Remove all 1": [Remove] on the line is that', async (t) => {
  let { refused } = await refusedLines(t, 1);
  assert.deepEqual([linesOf(refused).length, refused.querySelector('button.rv-removeall')], [1, null]);
  ({ refused } = await refusedLines(t, 2));
  assert.equal(refused.querySelector('button.rv-removeall').textContent, S.review.removeAll(2));
});

test('the arrow keys with Alt, Ctrl or Meta are the browser\'s (Alt+Left is Back): a list of the tray leaves them alone', async (t) => {
  const { refused } = await refusedLines(t, 3);
  const [first, second] = linesOf(refused).map((line) => line.querySelector('button.rv-unblock'));
  const keys = refused.querySelector('.rv-traylines');
  first.focus();
  for (const modifier of ['altKey', 'ctrlKey', 'metaKey']) {
    for (const key of ['ArrowDown', 'ArrowUp', 'Home', 'End']) {
      const event = await keys.fire('keydown', { key, target: first, [modifier]: true });
      assert.deepEqual([event.defaultPrevented, focusOn(first)], [false, true], `${modifier} ${key}`);
    }
  }
  const event = await keys.fire('keydown', { key: 'ArrowDown', target: first });
  assert.deepEqual([event.defaultPrevented, focusOn(second)], [true, true], 'without one the list walks its lines');
});

test('a list of the tray that went and comes back starts folded again', async (t) => {
  const world = model();
  const ids = Array.from({ length: LIST_FOLD + 2 }, (_, index) => `e_g${index}`);
  for (const id of ids) world.missing.add(id); // decided in a terminal since: they are in no list any more
  const browser = browserData(draftOf(...ids.map((id) => [id, 'confirm'])));
  const ui = await opened(t, { world, project: EDIT, storage: browser.open() });
  const { gone } = trayOf(ui);
  const whole = browser.data.get(KEY);
  assert.equal(linesOf(gone).length, LIST_FOLD);
  await gone.querySelector('button.rv-showall').click();
  assert.equal(linesOf(gone).length, ids.length);
  const other = browser.open();
  other.removeItem(KEY); // another window cleared the draft
  await ui.server.flush();
  assert.equal(gone.hidden, true);
  other.setItem(KEY, whole); // and put it back
  await ui.server.flush();
  assert.deepEqual([gone.hidden, linesOf(gone).length, gone.querySelector('button.rv-showall').getAttribute('aria-expanded')], [false, LIST_FOLD, 'false']);
});

test('a tray that was unfolded where no row can be decided is folded again the next time it comes there; a tray without a note or a list has nothing to fold', async (t) => {
  let ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'])) });
  const tray = ui.root.querySelector('.rv-tray');
  let { unfold } = trayOf(ui);
  const state = () => [tray.classList.contains('foldable'), tray.classList.contains('folded'), unfold.hidden, unfold.getAttribute('aria-expanded')];
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  await unfold.click();
  assert.deepEqual(state(), [true, false, false, 'true']);
  await entriesOf(ui).queue.click();
  await ui.server.flush();
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  assert.deepEqual(state(), [true, true, false, 'false'], 'folded, as on the first visit');
  // No decision in the draft: the tray holds its counts and buttons only.
  ui = await opened(t, { project: EDIT });
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  ({ unfold } = trayOf(ui));
  assert.deepEqual([ui.root.querySelector('.rv-tray').classList.contains('foldable'), unfold.hidden, unfold.textContent], [false, true, '']);
});

test('the head of the list is built anew only when it says something else: its button is the same element after the numbers were read again', async (t) => {
  const ui = await at(t, ['pair', 'L3-L2', 'related_to']);
  const button = ui.root.querySelector('.rv-listhead button.rv-deferlane');
  assert.ok(button);
  ui.screen.pick({ kind: 'lane', pair: 'L3-L2', type: 'related_to' }); // the same lane again: its numbers are read, and say the same
  await ui.server.flush();
  ui.screen.drawListHead();
  assert.equal(ui.root.querySelector('.rv-listhead button.rv-deferlane') === button, true, 'a press that began on it lands on it');
});

// --- the requests that write: the rules around an answer ------------------------------------------------------
test('[Keep that batch] does nothing while a request is on its way: the decisions it carries stay in the draft', async (t) => {
  const { first, ui } = await twoBatches(t);
  ui.screen.pick({ kind: 'view', view: 'batched' });
  await ui.server.flush();
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  const before = ui.storage.data.get(KEY);
  await trayOf(ui).replace.querySelector('button.rv-keepbatch').click();
  assert.equal(ui.storage.data.get(KEY), before, 'the draft and the batch being replaced are as they were sent');
  assert.equal(storedReplaces(ui.storage).id, first.id);
  await ui.server.flush();
  await pressed;
  assert.deepEqual([first.state, stored(ui.storage)], ['superseded', []]);
});

test('after [Abandon] was refused because the server is busy with another request of this GUI the numbers are read again', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world });
  await cardOn(ui).querySelector('button.rv-abandon').click();
  const pressed = press(ui, cardOn(ui).querySelector('button.rv-abandonyes'));
  await settled();
  const from = ui.server.calls.length;
  await ui.server.refuse(ui.server.posts()[0], { code: 'GUI_BUSY', message: 'the GUI is preparing another change' }, 423);
  await pressed;
  await ui.server.flush();
  assert.deepEqual(since(ui, from), ['GET /api/review/summary']);
  assert.equal(cardOn(ui).querySelector('.rv-cardnotice .rv-refusedtitle').textContent, F.title.abandon);
});

test('no answer came to [Abandon] and the batch is not there any more: the page says that, not that the server cannot be reached, and shows the batches', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world });
  await cardOn(ui).querySelector('button.rv-abandon').click();
  const pressed = press(ui, cardOn(ui).querySelector('button.rv-abandonyes'));
  await settled();
  world.sessions = []; // its folder was taken away in a terminal
  world.batched = [];
  const toasts = ui.page.toasts.length;
  await ui.server.lose(ui.server.posts()[0], { carried: false });
  await ui.server.flush();
  await pressed;
  await ui.server.flush();
  const said = [...ui.page.toasts.slice(toasts).map(([text]) => text), ui.root.querySelector('.rv-center').textContent].join(' ');
  assert.equal(said.includes(F.lost.unreachableAbandon), false);
  assert.equal(ui.nav.hash, '#review/view/batched', 'a batch that is gone has no card: the list of batches is shown');
  assert.equal(ui.screen.cardBox.hidden, true);
});

test('no answer came to [Prepare batch] and the page shows another project by then: nothing of that project\'s work folder is read for it, and the draft that was sent is left as it is stored', async (t) => {
  const storage = memory(draftOf(['e_a1', 'confirm'], ['e_b2', 'defer']));
  const ui = await opened(t, { project: EDIT, storage });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  const [post] = ui.server.posts();
  ui.page.project = { ...EDIT, projectRoot: '/work/other' }; // a GUI started later on the same address
  ui.screen.show(true);
  await ui.server.flush(post);
  const from = ui.server.calls.length;
  await ui.server.lose(post, { carried: true });
  await ui.server.flush();
  await pressed;
  assert.deepEqual(since(ui, from), [], 'no list of batches, no card: they would be the other project\'s');
  assert.deepEqual(kinds(storage), [['e_a1', 'confirm'], ['e_b2', 'defer']], 'whether the batch was prepared is not known: nothing leaves the stored draft on a guess');
  assert.deepEqual([ui.page.toasts, trayOf(ui).refused.hidden], [[], true]);
});

test('after a lost [Save defers] the deferred list is read for a bounded number of pages: a lane longer than that could not be compared', async (t) => {
  const world = model();
  const row = world.queue.find((item) => item.id === 'e_a1');
  world.deferred = Array.from({ length: LOST_PAGES * PAGE + 30 }, (_, index) => ({ ...row, id: `e_w${String(index).padStart(4, '0')}`, defer: { note: null, recordedAt: '2026-11-10T01:30:00.123456Z' } }));
  const storage = memory(draftOf(['e_a1', 'defer']));
  const ui = await opened(t, { world, project: EDIT, storage });
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  const from = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: false });
  for (let round = 0; round < 40 && ui.server.waiting().length; round += 1) await ui.server.flush();
  await pressed;
  assert.equal(finds(ui, from).filter((call) => call.params.view === 'deferred').length, LOST_PAGES);
  assert.deepEqual([kinds(storage), trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent], [[['e_a1', 'defer']], F.lost.defersUnknown(1)]);
});

test('the items of a [Save defers] request that was answered are free again while the next request of the press is on its way', async (t) => {
  const world = model();
  const ids = Array.from({ length: DEFER_MAX + 2 }, (_, index) => `e_m${String(index).padStart(4, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2)));
  const storage = memory(draftOf(...ids.map((id) => [id, 'defer'])));
  const ui = await at(t, ['pair', 'L3-L1', 'depends_on'], { world, storage });
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  await ui.server.answer(ui.server.posts()[0]);
  assert.equal(ui.server.posts().length, 2, 'the second request is on its way');
  assert.ok(ui.row(ids[0]), 'a row of the first request is still on the page that was read before the press');
  assert.equal(ui.row(ids[0]).classList.contains('sending'), false, 'it is not locked any more');
  await ui.toggle(ids[0], 'confirm').click();
  assert.deepEqual(stored(storage).map((item) => [item.edgeId, item.decision]), [[ids[DEFER_MAX], 'defer'], [ids[DEFER_MAX + 1], 'defer'], [ids[0], 'confirm']]);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(storage), [[ids[0], 'confirm']]);
});

// --- a list read again under a note that is being typed -----------------------------------------------------
// (Found by the last review of the stage: verify-lost-note-crosses-rows.)

// A lane of `n` rows of one hub, 50 to a page.
function sixtyRows(n = 60) {
  const world = model();
  world.lanes = [lane('L2', 'L1', 'depends_on', n)];
  world.queue = Array.from({ length: n }, (_, i) => edgeRow(`e_${String(i + 1).padStart(3, '0')}`, REQ_B, HUB1, { hubRows: n }));
  world.rejected = [];
  return world;
}

const noteIn = (storage, id) => (stored(storage).find((item) => item.edgeId === id) || {}).note;

// Two windows of one profile on that lane. Window b is on page 2 with a deferred row 52 that has its own
// note, and the person is writing the note of row 51 there. Window a's [Prepare batch] of a row of page 1
// is answered: window b reads its list again and row 51 is on page 1 now.
async function typingWhileTheListMoves(t, { composing }) {
  const world = sixtyRows();
  const browser = browserData();
  const a = await at(t, ['pair', 'L2-L1', 'depends_on'], { world, storage: browser.open() });
  const b = await at(t, ['pair', 'L2-L1', 'depends_on'], { world, storage: browser.open() });
  await b.screen.nextButton.click();
  await b.server.flush();
  assert.deepEqual(b.ids().slice(0, 2), ['e_051', 'e_052']);
  await b.toggle('e_052', 'defer').click();
  await b.row('e_052').querySelector('.rv-open').click();
  const { note } = trayOf(b);
  note.value = 'the note of 052';
  await note.fire('input');
  await b.toggle('e_051', 'defer').click();
  await b.row('e_051').querySelector('.rv-open').click();
  note.focus();
  note.value = 'note of 051 ';
  await note.fire('input');
  await a.toggle('e_001', 'confirm').click();
  const pressed = press(a, trayOf(a).prepare);
  await settled();
  if (composing) {
    await note.fire('compositionstart');
    note.value = 'note of 051 ㅎ';
    await note.fire('input', { isComposing: true });
  }
  await a.server.flush();
  await pressed;
  await b.server.flush();
  return { b, note };
}

for (const composing of [true, false]) {
  test(`a list that is read again under a note that is being typed (${composing ? 'a syllable is open' : 'plain typing'}) selects no other row: what is typed next lands in no other decision's note`, async (t) => {
    const { b, note } = await typingWhileTheListMoves(t, { composing });
    assert.deepEqual(b.ids().slice(0, 2), ['e_052', 'e_053'], 'row 51 is on page 1 now');
    assert.equal(b.screen.selected, null, 'no row is selected in its place');
    assert.deepEqual([note.disabled, note.getAttribute('readonly'), note.value], [false, '', ''], 'the field is read-only and empty');
    assert.ok(focusOn(note), 'and keeps the keyboard: no key typed on reaches the list or a row');
    assert.deepEqual(b.page.toasts.at(-1), [S.review.noteRowLeft, 'info']);
    assert.equal(b.screen.noteLabel.textContent, S.review.note);
    // What the browser still delivers of the typing: the end of the syllable, or one more character.
    if (composing) {
      note.value = 'note of 051 한';
      await note.fire('input', { isComposing: true });
      await note.fire('compositionend');
    } else {
      note.value = 'x';
      await note.fire('input');
    }
    assert.deepEqual([noteIn(b.storage, 'e_052'), noteIn(b.storage, 'e_051')], ['the note of 052', composing ? 'note of 051 ㅎ' : 'note of 051 '],
      'the note of row 52 is its own, and the note of row 51 holds what was written for it');
    if (composing) assert.equal(note.value, '', 'what the syllable ended as is in no field');
    // The row is picked again by the person: its own note is in the field.
    await b.row('e_052').querySelector('.rv-open').click();
    assert.deepEqual([b.screen.selected, note.value, note.disabled, note.getAttribute('readonly')], ['e_052', 'the note of 052', false, null]);
    note.value = 'the note of 052, longer';
    await note.fire('input');
    assert.equal(noteIn(b.storage, 'e_052'), 'the note of 052, longer');
  });
}

test('a note field that is given to another row while a syllable is open is written with that row\'s note, and the end of the syllable is not stored', async (t) => {
  const ui = await opened(t, { project: EDIT });
  await ui.toggle('e_a1', 'confirm').click();
  await ui.toggle('e_b2', 'reject').click();
  await ui.row('e_b2').querySelector('.rv-open').click();
  const { note } = trayOf(ui);
  note.value = 'the note of b2';
  await note.fire('input');
  await ui.row('e_a1').querySelector('.rv-open').click();
  note.focus();
  await note.fire('compositionstart');
  note.value = 'ㅎ';
  await note.fire('input', { isComposing: true });
  // The selection moves without the keyboard leaving the field (no press of the person does that today;
  // the rule is held all the same).
  ui.screen.select('e_b2');
  assert.equal(note.value, 'the note of b2', 'the field is written under the open syllable');
  note.value = 'the note of b2한';
  await note.fire('input', { isComposing: true });
  await note.fire('compositionend');
  assert.deepEqual([noteIn(ui.storage, 'e_b2'), noteIn(ui.storage, 'e_a1'), note.value], ['the note of b2', 'ㅎ', 'the note of b2']);
  note.value = 'the note of b2!';
  await note.fire('input');
  assert.equal(noteIn(ui.storage, 'e_b2'), 'the note of b2!', 'typing after that is the note of the row the field names');
});

for (const sign of ['focus', 'compositionstart']) {
  test(`a syllable that was open when the list moved and whose end the browser never reports does not keep later typing out of a note (the field gets the keyboard again: ${sign})`, async (t) => {
    const { b, note } = await typingWhileTheListMoves(t, { composing: true });
    await b.row('e_052').querySelector('.rv-open').click();
    note.focus();
    await note.fire(sign);
    note.value = 'the note of 052 and more';
    await note.fire('input', { isComposing: sign === 'compositionstart' });
    assert.equal(noteIn(b.storage, 'e_052'), 'the note of 052 and more');
  });
}

// --- a lost [Save defers] and a defer somebody else recorded ------------------------------------------------
// (Found by the last review of the stage: verify-lost-defer-other-record.)

// A defer of e_a1 with a note in the draft; `theirs`: the note another profile recorded a defer of the
// same Edge with meanwhile (undefined: nobody did).
async function deferWithNote(t, mine, theirs) {
  const world = model();
  const ui = await opened(t, { project: EDIT, world });
  await ui.toggle('e_a1', 'defer').click();
  await ui.row('e_a1').querySelector('.rv-open').click();
  const { note } = trayOf(ui);
  note.value = mine;
  await note.fire('input');
  if (theirs !== undefined) {
    const row = world.queue.find((item) => item.id === 'e_a1');
    world.queue = world.queue.filter((item) => item !== row);
    world.deferred.push({ ...row, defer: { note: theirs, recordedAt: '2026-11-10T01:30:00.123456Z' } });
  }
  return { world, ui };
}

test('after a lost [Save defers] a defer that the work folder holds with another note is not the one this press asked for: it stays in the draft with its note, and nothing says it was recorded', async (t) => {
  for (const [theirs, lang] of [['their reason', S], [null, KO]]) {
    const { world, ui } = await deferWithNote(t, 'my reason to wait', theirs);
    const pressed = press(ui, trayOf(ui).save);
    await settled();
    await ui.server.lose(ui.server.posts().at(-1), { carried: false }); // the request never arrived
    await ui.server.flush();
    await pressed;
    assert.deepEqual(stored(ui.storage).map((item) => [item.edgeId, item.decision, item.note]), [['e_a1', 'defer', 'my reason to wait']], 'the decision and its note are still in the draft');
    assert.deepEqual(world.deferred.map((item) => [item.id, item.defer.note]), [['e_a1', theirs]]);
    assert.deepEqual(ui.page.toasts.filter(([text]) => text === S.review.refused.lost.defersSaved(1)), [], 'no toast says that the item was recorded');
    assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, S.review.refused.lost.defersOther(1));
    assert.match(lang.review.refused.lost.defersOther(1), /1/);
    assert.match(lang.review.refused.lost.defersOther(3), /3/);
  }
});

test('after a lost [Save defers] a defer that was carried out is found with its own note (as the server stores it) and leaves the draft', async (t) => {
  const { world, ui } = await deferWithNote(t, '  my reason to wait \n');
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  await ui.server.lose(ui.server.posts().at(-1), { carried: true });
  await ui.server.flush();
  await pressed;
  assert.deepEqual(world.deferred.map((item) => [item.id, item.defer.note]), [['e_a1', 'my reason to wait']]);
  assert.deepEqual(stored(ui.storage), []);
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.refused.lost.defersSaved(1), 'info']);
});

// --- a note field that has the keyboard when its decision or its row goes ------------------------------------
// (Found by the reviews of the two fixes above: verify-mine-typed-keys-decide-a-row,
// verify-mine-no-row-no-tab-stop, verify-r2-caret-key-then-letters-decide.)

// What somebody who is typing goes on typing: each key reaches whatever has the keyboard.
async function typeOn(ui, keys) {
  const list = ui.root.querySelector('.rv-list');
  for (const key of keys) {
    const target = focused();
    await (list.contains(target) ? list : target).fire('keydown', { key, target });
  }
}

// Letters and the keys that move a caret, as somebody types them into a note.
const TYPED = ['End', ...'record', 'Home', 'ArrowUp', 'ArrowDown', ...'record'];
const parked = (note) => [note.disabled, note.getAttribute('readonly'), note.value];

for (const how of ['took the decision back', 'prepared a batch with it', 'recorded its defer']) {
  test(`the note field keeps the keyboard, read-only, when another window ${how} while somebody is typing in it: a toast says why, and nothing typed on decides a row`, async (t) => {
    const world = model();
    const browser = browserData();
    const a = await at(t, [], { world, storage: browser.open() });
    const b = await at(t, [], { world, storage: browser.open() });
    const decision = how === 'recorded its defer' ? 'defer' : 'confirm';
    await b.toggle('e_c3', decision).click();
    await b.row('e_c3').querySelector('.rv-open').click();
    const { note } = trayOf(b);
    note.focus();
    note.value = 'to ';
    await note.fire('input');
    assert.deepEqual(stored(a.storage).map((item) => [item.edgeId, item.note]), [['e_c3', 'to ']], 'the other window has the same draft');
    if (how === 'took the decision back') await a.toggle('e_c3', decision).click();
    else {
      const pressed = press(a, trayOf(a)[decision === 'defer' ? 'save' : 'prepare']);
      await a.server.flush();
      await pressed;
    }
    await b.server.flush();
    assert.deepEqual(stored(b.storage), [], 'the decision is not in the draft any more');
    assert.ok(focusOn(note), 'the keyboard is where it was: not on a row, and not on the list, whose arrow keys lead to a row');
    assert.deepEqual(parked(note), [false, '', ''], 'the field is not switched off: it is read-only and empty');
    assert.deepEqual(b.page.toasts.filter(([text]) => text === S.review.noteOff), [[S.review.noteOff, 'info']], 'one toast says why');
    assert.deepEqual(b.page.toasts.filter(([text]) => text === S.review.noteRowLeft), [], 'and none says that the decision is kept in the draft');
    if (how === 'took the decision back') assert.equal(b.screen.selected, 'e_c3');
    else assert.deepEqual([b.ids().includes('e_c3'), b.screen.selected], [false, null], 'the row left the list, and no other row is selected under the caret');
    await typeOn(b, TYPED);
    note.value = 'late'; // (what a browser may still deliver of a syllable)
    await note.fire('input');
    assert.deepEqual(stored(b.storage), [], 'no row has a decision nobody chose, and nothing is a note');
    assert.ok(focusOn(note));
    // The keyboard leaves the field (Tab, a press elsewhere): now it is switched off, and the keys of the
    // list work as they did.
    b.screen.listBox.focus();
    await note.fire('blur');
    assert.deepEqual([note.disabled, note.getAttribute('readonly')], [true, null]);
    await typeOn(b, ['ArrowDown']);
    const row = b.screen.selected;
    assert.ok(row && focusOn(b.row(row).querySelector('.rv-open')));
    await typeOn(b, 'c');
    assert.deepEqual(kinds(b.storage), [[row, 'confirm']]);
  });
}

test('a syllable that was open when the field went read-only does not keep later typing out of the note when the decision comes back under the caret', async (t) => {
  const world = model();
  const browser = browserData();
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  await b.toggle('e_c3', 'confirm').click();
  await b.row('e_c3').querySelector('.rv-open').click();
  const { note } = trayOf(b);
  note.focus();
  note.value = 'to ';
  await note.fire('input');
  await note.fire('compositionstart');
  note.value = 'to ㅎ';
  await note.fire('input', { isComposing: true });
  await a.toggle('e_c3', 'confirm').click(); // taken back in the other window: no event reaches the field
  await b.server.flush();
  assert.deepEqual(parked(note), [false, '', '']);
  await a.toggle('e_c3', 'confirm').click(); // and decided again
  await b.server.flush();
  assert.ok(focusOn(note));
  assert.deepEqual(parked(note), [false, null, 'to ㅎ'], 'the field is the note of that decision again');
  note.value = 'to ㅎplain';
  await note.fire('input');
  assert.equal(noteIn(b.storage, 'e_c3'), 'to ㅎplain', 'what is typed now is stored');
  b.screen.listBox.focus();
  await note.fire('blur');
  assert.equal(note.value, 'to ㅎplain', 'and is still in the field when the keyboard leaves it');
});

test('what a syllable still brings after the read-only state ended is not stored: the note is as it was, and typing after it is stored', async (t) => {
  const world = model();
  const browser = browserData();
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  await b.toggle('e_c3', 'confirm').click();
  await b.row('e_c3').querySelector('.rv-open').click();
  const { note } = trayOf(b);
  note.focus();
  note.value = 'to ';
  await note.fire('input');
  await note.fire('compositionstart');
  note.value = 'to ㅎ';
  await note.fire('input', { isComposing: true });
  await a.toggle('e_c3', 'confirm').click(); // taken back in the other window
  await b.server.flush();
  await a.toggle('e_c3', 'confirm').click(); // and decided again
  await b.server.flush();
  assert.deepEqual(parked(note), [false, null, 'to ㅎ']);
  note.value = 'to ㅎ하'; // (a browser that kept the syllable open over the read-only state)
  await note.fire('input', { isComposing: true });
  assert.equal(noteIn(b.storage, 'e_c3'), 'to ㅎ');
  note.value = 'to ㅎ한';
  await note.fire('compositionend');
  assert.deepEqual([note.value, noteIn(b.storage, 'e_c3')], ['to ㅎ', 'to ㅎ'], 'the field is written again from the note');
  note.value = 'to ㅎ and on';
  await note.fire('input');
  assert.equal(noteIn(b.storage, 'e_c3'), 'to ㅎ and on');
});

for (const how of ['ends without a word', 'goes on']) {
  test(`the note field is given straight to another decided row under an open syllable, with the keyboard left in it (the syllable ${how}): what is typed outside a syllable is that row's note, what the syllable brings is not`, async (t) => {
    const ui = await opened(t, { project: EDIT });
    const { note } = trayOf(ui);
    await ui.toggle('e_a1', 'reject').click();
    await ui.row('e_a1').querySelector('.rv-open').click();
    note.focus();
    note.value = 'y ';
    await note.fire('input');
    await ui.toggle('e_c3', 'confirm').click();
    await ui.row('e_c3').querySelector('.rv-open').click();
    note.value = 'to ';
    await note.fire('input');
    await note.fire('compositionstart');
    note.value = 'to ㅎ';
    await note.fire('input', { isComposing: true });
    await ui.row('e_a1').querySelector('.rv-open').click(); // (a browser that leaves the keyboard where it is when a button is pressed)
    assert.deepEqual([ui.screen.selected, focusOn(note), parked(note)], ['e_a1', true, [false, null, 'y ']]);
    if (how === 'goes on') {
      note.value = 'y ㅎ';
      await note.fire('input', { isComposing: true });
      assert.equal(noteIn(ui.storage, 'e_a1'), 'y ', 'an input of the syllable is not this row\'s note');
      note.value = 'y 한';
      await note.fire('compositionend');
      assert.deepEqual([note.value, noteIn(ui.storage, 'e_a1')], ['y ', 'y '], 'and neither is what it ends as');
    }
    note.value = 'y plain';
    await note.fire('input');
    assert.equal(noteIn(ui.storage, 'e_a1'), 'y plain', 'what is typed now is stored');
    ui.screen.listBox.focus();
    await note.fire('blur');
    assert.deepEqual([note.value, noteIn(ui.storage, 'e_a1'), noteIn(ui.storage, 'e_c3')], ['y plain', 'y plain', 'to ㅎ'], 'and stays; the first row keeps its note');
  });
}

test('a row that leaves the list while the keyboard is on the row, not in the note field: no toast speaks of a note field', async (t) => {
  const world = model();
  const browser = browserData();
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  await b.toggle('e_c3', 'confirm').click();
  await a.toggle('e_a1', 'defer').click();
  await b.server.flush();
  await b.row('e_c3').querySelector('.rv-open').click();
  b.row('e_c3').querySelector('.rv-open').focus();
  prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'reject', revision: 1 }] }); // another profile's batch takes the Edge
  const toasts = b.page.toasts.length;
  await a.toggle('e_a1', 'defer').click(); // taken back in the other window: this window reads its list again
  await b.server.flush();
  assert.equal(b.ids().includes('e_c3'), false);
  assert.deepEqual(kinds(b.storage), [['e_c3', 'confirm']], 'the decision is still in the draft');
  assert.deepEqual(b.page.toasts.slice(toasts).filter(([text]) => [S.review.noteRowLeft, S.review.noteOff].includes(text)), []);
});

test('a row whose decision was not sent leaves the list while a request with another decision has no answer: the toast says where its note is', async (t) => {
  const world = model();
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_c3', 'defer', 1, 'c3 '], ['e_a1', 'reject', 1, 'a1 '])) });
  const { prepare, note } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body.decisions.map((item) => item.edgeId), ['e_a1']);
  await ui.row('e_c3').querySelector('.rv-open').click();
  note.focus();
  note.value = 'c3 three';
  await note.fire('input');
  prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'reject', revision: 1 }] }); // another profile's batch takes the row of the note
  const toasts = ui.page.toasts.length;
  await ui.server.lose(ui.server.posts()[0], { carried: false });
  await ui.server.flush();
  await pressed;
  await ui.server.flush();
  assert.equal(ui.ids().includes('e_c3'), false);
  assert.deepEqual(ui.page.toasts.slice(toasts).filter(([text]) => [S.review.noteRowLeft, S.review.noteOff].includes(text)), [[S.review.noteRowLeft, 'info']]);
  assert.equal(noteIn(ui.storage, 'e_c3'), 'c3 three');
});

test('a list that is read again under the caret while the row of the note stays on the page says nothing, and the note goes on', async (t) => {
  const world = model();
  const browser = browserData();
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  await a.toggle('e_a1', 'defer').click();
  await b.toggle('e_c3', 'confirm').click();
  await b.row('e_c3').querySelector('.rv-open').click();
  const { note } = trayOf(b);
  note.focus();
  note.value = 'to ';
  await note.fire('input');
  const [toasts, lists] = [b.page.toasts.length, b.server.asked('/api/find').length];
  await a.toggle('e_a1', 'defer').click(); // another decision is taken back in the other window: this window reads its list again
  await b.server.flush();
  assert.ok(b.server.asked('/api/find').length > lists, 'the list was read again');
  assert.deepEqual([b.screen.selected, focusOn(note), parked(note)], ['e_c3', true, [false, null, 'to ']]);
  assert.deepEqual(b.page.toasts.slice(toasts).filter(([text]) => [S.review.noteRowLeft, S.review.noteOff].includes(text)), []);
  note.value = 'to go on';
  await note.fire('input');
  assert.equal(noteIn(b.storage, 'e_c3'), 'to go on');
});

test('a row without a decision that the person picks while the keyboard stays in the note field of another row: the field is read-only, and no toast speaks of a decision that left', async (t) => {
  const ui = await opened(t, { project: EDIT });
  const { note } = trayOf(ui);
  await ui.toggle('e_c3', 'confirm').click();
  await ui.row('e_c3').querySelector('.rv-open').click();
  note.focus();
  note.value = 'c3 ';
  await note.fire('input');
  const toasts = ui.page.toasts.length;
  await ui.row('e_a1').querySelector('.rv-open').click(); // (a browser that leaves the keyboard where it is when a button is pressed)
  assert.deepEqual([ui.screen.selected, focusOn(note), parked(note)], ['e_a1', true, [false, '', '']]);
  assert.deepEqual(ui.page.toasts.slice(toasts), []);
  assert.deepEqual(stored(ui.storage).map((item) => [item.edgeId, item.decision, item.note]), [['e_c3', 'confirm', 'c3 ']]);
});

test('a row that leaves the list while its own [Prepare batch] has no answer yet: no toast says its decision is kept in the draft; the one that comes says what became of it', async (t) => {
  const world = model();
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_c3', 'defer', 1, 'c3 '], ['e_a1', 'reject', 1, 'a1 '])) });
  const { prepare, note } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  await ui.row('e_a1').querySelector('.rv-open').click();
  note.focus(); // the note is on its way with its decision: the field is read-only, and has the keyboard
  assert.deepEqual(parked(note), [false, '', 'a1 ']);
  const toasts = ui.page.toasts.length;
  await ui.server.lose(ui.server.posts()[0], { carried: true });
  await ui.server.flush();
  await pressed;
  await ui.server.flush();
  assert.deepEqual(ui.page.toasts.slice(toasts), [[F.lost.prepared(world.sessions[0].hash8), 'info']]);
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'defer']]);
});

test('in a narrow window the note field that keeps the keyboard stays on screen, and the pane is not switched; it is folded away when the keyboard leaves it', async (t) => {
  const world = model();
  const browser = browserData();
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  b.page.narrow = true;
  await b.toggle('e_c3', 'reject').click();
  await b.row('e_c3').querySelector('.rv-open').click(); // the evidence takes the place of the list
  assert.equal(b.screen.root.dataset.pane, 'evidence');
  const { note } = trayOf(b);
  const tray = b.root.querySelector('.rv-tray');
  note.focus();
  assert.equal(tray.classList.contains('no-note'), false);
  await a.toggle('e_c3', 'reject').click(); // taken back in the other window
  await b.server.flush();
  assert.ok(focusOn(note));
  assert.deepEqual([parked(note), tray.classList.contains('no-note'), b.screen.root.dataset.pane], [[false, '', ''], false, 'evidence']);
  b.screen.evidenceBox.focus();
  await note.fire('blur');
  assert.deepEqual([note.disabled, tray.classList.contains('no-note')], [true, true]);
});

test('a note field that keeps the keyboard does not hand it to a refusal that is on screen, and a refusal that goes later does not put it on a row', async (t) => {
  const world = model();
  const browser = browserData(draftOf(['e_c3', 'defer', 1, 'c3 '], ['e_a1', 'reject', 1, 'a note the server does not take']));
  const a = await at(t, [], { world, storage: browser.open() });
  const b = await at(t, [], { world, storage: browser.open() });
  const { prepare, note, refused } = trayOf(b);
  prepare.focus();
  const pressed = press(b, prepare);
  await settled();
  await b.server.refuse(b.server.posts()[0], like(errorSample('a note that is refused').body.error, { at: { list: 'decisions', index: 0, field: 'note' } }), 400);
  await pressed;
  await b.server.flush();
  assert.equal(refused.hidden, false);
  await b.row('e_c3').querySelector('.rv-open').click();
  note.focus();
  await a.toggle('e_c3', 'defer').click(); // taken back in the other window
  await b.server.flush();
  assert.deepEqual([parked(note), refused.hidden], [[false, '', ''], false]);
  assert.ok(focusOn(note), 'the keyboard stays in the field');
  await typeOn(b, 'rec');
  await a.toggle('e_a1', 'reject').click(); // the refused decision is taken back as well: the refusal goes
  await b.server.flush();
  assert.equal(refused.hidden, true);
  assert.ok(focusOn(note), 'and still does');
  await typeOn(b, 'ord');
  assert.deepEqual(stored(b.storage), []);
  assert.deepEqual(b.page.toasts.filter(([text]) => text === S.review.noteOff).length, 1);
});

test('a list that comes while the note field keeps the keyboard selects no row under it, whatever list it is; no toast when the person went there', async (t) => {
  const ui = await opened(t, { project: EDIT });
  const { note } = trayOf(ui);
  await ui.toggle('e_c3', 'confirm').click();
  await ui.row('e_c3').querySelector('.rv-open').click();
  note.focus();
  note.value = 'c3 ';
  await note.fire('input');
  const toasts = ui.page.toasts.length;
  ui.screen.pick({ kind: 'view', view: 'rejected' }); // (a browser that leaves the keyboard where it is when a button is pressed; Back and Forward)
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_r1']);
  assert.ok(focusOn(note));
  assert.deepEqual([ui.screen.selected, parked(note)], [null, [false, '', '']]);
  assert.equal(ui.page.toasts.length, toasts);
  assert.deepEqual(stored(ui.storage).map((item) => [item.edgeId, item.note]), [['e_c3', 'c3 ']], 'the decision and its note are in the draft');
  const stops = ui.root.querySelector('.rv-list').querySelectorAll('button').filter((button) => button.getAttribute('tabindex') === '0');
  assert.deepEqual(stops, [ui.row('e_r1').querySelector('.rv-open')], 'the list has its stop for Tab');
  // The person picks the row: the field is that row's (it has no decision, so no note can be written).
  ui.row('e_r1').querySelector('.rv-open').focus();
  await note.fire('blur');
  await ui.row('e_r1').querySelector('.rv-open').click();
  assert.deepEqual([ui.screen.selected, note.disabled], ['e_r1', true]);
});

for (const where of ['the note of another row', 'the refused note itself']) {
  test(`a refused note does not take the keyboard out of the note field (the caret is in ${where}): the selection stays, and the row and the tray say what was refused`, async (t) => {
    const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_c3', 'defer', 1, 'c3 '], ['e_a1', 'reject', 1, 'a note the server does not take'])) });
    const { prepare, note, refused } = trayOf(ui);
    const pressed = press(ui, prepare);
    await settled();
    assert.deepEqual(ui.server.posts()[0].body.decisions.map((item) => item.edgeId), ['e_a1']);
    const mine = where === 'the refused note itself' ? 'e_a1' : 'e_c3';
    await ui.row(mine).querySelector('.rv-open').click();
    note.focus();
    await ui.server.refuse(ui.server.posts()[0], like(errorSample('a note that is refused').body.error, { at: { list: 'decisions', index: 0, field: 'note' } }), 400);
    await pressed;
    await ui.server.flush();
    assert.equal(ui.screen.selected, mine, 'the field is not given to another Edge under the caret');
    assert.ok(focusOn(note), 'the keyboard stays in the field');
    assert.deepEqual(parked(note), [false, null, mine === 'e_a1' ? 'a note the server does not take' : 'c3 ']);
    assert.deepEqual([ui.row('e_a1').querySelector('.rv-rowblocked').hidden, ui.row('e_a1').querySelector('.rv-rowblocked').textContent], [false, S.review.noteRefusedRow]);
    assert.deepEqual(linesOf(refused).map((item) => item.dataset.edge), ['e_a1'], 'the tray names the Edge');
    note.value += 'record';
    await note.fire('input');
    assert.deepEqual(stored(ui.storage).map((item) => [item.edgeId, item.decision, item.note]), mine === 'e_a1'
      ? [['e_c3', 'defer', 'c3 '], ['e_a1', 'reject', 'a note the server does not takerecord']] : [['e_c3', 'defer', 'c3 record'], ['e_a1', 'reject', 'a note the server does not take']],
    'what is typed on is the note of the row the field names, and no decision is changed');
  });
}

for (const way of ['ArrowDown', 'a click on another row']) {
  test(`a list with no row selected keeps one stop for Tab, the main button of its first row, until a row is selected (${way})`, async (t) => {
    const { b, note } = await typingWhileTheListMoves(t, { composing: false });
    const list = b.root.querySelector('.rv-list');
    const open = (id) => b.row(id).querySelector('.rv-open');
    const stops = () => list.querySelectorAll('button').filter((button) => button.getAttribute('tabindex') === '0');
    assert.equal(b.screen.selected, null);
    assert.ok(focusOn(note), 'the keyboard is still in the note field');
    assert.deepEqual(stops(), [open('e_052')], 'Tab from there, or into the list later, reaches the first row');
    assert.deepEqual(b.page.toasts.filter(([text]) => text === S.review.noteOff), [], 'the toast of a row that went is the only one');
    open('e_052').focus(); // Tab
    await note.fire('blur');
    assert.equal(note.disabled, true);
    const before = stored(b.storage);
    await list.fire('keydown', { key: 'c', target: open('e_052') });
    assert.deepEqual(stored(b.storage), before, 'a letter decides nothing while no row is selected');
    if (way === 'ArrowDown') {
      await list.fire('keydown', { key: 'ArrowDown', target: open('e_052') });
      assert.equal(b.screen.selected, 'e_052', 'the arrow keys start at the first row');
      assert.ok(focusOn(open('e_052')));
      assert.ok(stops().length > 1 && stops().every((button) => b.row('e_052').contains(button)), 'the selected row is the stop now, with its decision buttons');
    } else {
      await open('e_053').click();
      assert.equal(b.screen.selected, 'e_053');
      assert.equal(open('e_052').getAttribute('tabindex'), '-1', 'the first row gives the stop back');
      assert.ok(stops().length > 1 && stops().every((button) => b.row('e_053').contains(button)));
    }
  });
}

test('a syllable that was open when the field was given to another row and that ends as the keyboard leaves the field (the browser reports no end) leaves that row\'s own note in the field', async (t) => {
  const ui = await opened(t, { project: EDIT });
  await ui.toggle('e_a1', 'confirm').click();
  await ui.toggle('e_b2', 'reject').click();
  await ui.row('e_b2').querySelector('.rv-open').click();
  const { note } = trayOf(ui);
  note.value = 'the note of b2';
  await note.fire('input');
  await ui.row('e_a1').querySelector('.rv-open').click();
  note.focus();
  await note.fire('compositionstart');
  note.value = 'ㅎ';
  await note.fire('input', { isComposing: true });
  ui.screen.select('e_b2');
  note.value = 'the note of b2한'; // the browser puts the syllable into the field as the keyboard goes
  await note.fire('blur');
  assert.deepEqual([note.value, noteIn(ui.storage, 'e_b2'), noteIn(ui.storage, 'e_a1')], ['the note of b2', 'the note of b2', 'ㅎ']);
});

test('text that reaches a note field which is switched off (a batch holds the Edge of its decision) is nobody\'s note', async (t) => {
  const world = model();
  prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['view', 'batched'], { world, storage: memory(draftOf(['e_a1', 'reject', 1, 'written before the batch'])) });
  await ui.row('e_a1').querySelector('.rv-open').click();
  const { note } = trayOf(ui);
  assert.deepEqual([ui.screen.selected, ui.screen.standing('e_a1'), note.disabled, note.value], ['e_a1', 'held', true, '']);
  note.value = 'late text'; // (a browser delivers the end of a syllable to a field that was switched off under it)
  await note.fire('input');
  assert.equal(noteIn(ui.storage, 'e_a1'), 'written before the batch');
});

test('the sentence of a lost [Save defers] counts an item that somebody else deferred with another note once, and never says that none of something stays', async (t) => {
  const L = S.review.refused.lost;
  for (const recorded of [true, false]) {
    const world = model();
    const ui = await opened(t, { project: EDIT, world });
    const { note } = trayOf(ui);
    for (const [id, text] of [['e_a1', 'mine'], ['e_b2', 'plain']]) {
      await ui.toggle(id, 'defer').click();
      await ui.row(id).querySelector('.rv-open').click();
      note.value = text;
      await note.fire('input');
    }
    // What the work folder holds when the page asks: e_a1 deferred by somebody else with another note,
    // and e_b2 deferred as this press asked (the request was carried out for it) or not at all.
    const deferred = (id, text) => {
      const row = world.queue.find((item) => item.id === id);
      world.queue = world.queue.filter((item) => item !== row);
      world.deferred.push({ ...row, defer: { note: text, recordedAt: '2026-11-10T01:30:00.123456Z' } });
    };
    deferred('e_a1', 'theirs');
    if (recorded) deferred('e_b2', 'plain');
    const pressed = press(ui, trayOf(ui).save);
    await settled();
    await ui.server.lose(ui.server.posts().at(-1), { carried: false });
    await ui.server.flush();
    await pressed;
    assert.equal(trayOf(ui).refused.querySelector('.rv-refusedwhy').textContent, `${recorded ? L.defersSome(1, 0) : L.defersSome(0, 1)} ${L.defersOther(1)}`);
    assert.deepEqual(kinds(ui.storage), recorded ? [['e_a1', 'defer']] : [['e_a1', 'defer'], ['e_b2', 'defer']]);
  }
  for (const lang of [S, KO]) {
    const words = lang.review.refused.lost;
    assert.doesNotMatch(words.defersSome(1, 0), /0/);
    assert.doesNotMatch(words.defersSome(0, 2), /0/);
    assert.match(words.defersSome(2, 3), /2.*3/);
    assert.notEqual(words.defersSome(1, 0), words.defersSome(1, 1));
    assert.ok(lang.review.noteOff.length > 0 && lang.review.noteRowLeft.length > 0);
  }
});
