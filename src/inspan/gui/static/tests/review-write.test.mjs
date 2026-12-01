// The write side of the Review tab, second part: what the screen does around a request that writes.
// Where the keyboard goes, what is locked while a request is on its way, what a lost answer leads to,
// the lists of the tray, the draft checked against the work folder, and two windows. The screen runs on
// the stand-in DOM against the stand-in server (review-standin.mjs), which keeps to review-contract.json.
import assert from 'node:assert/strict';
import test from 'node:test';

import { DEFER_MAX, LOST_SESSIONS, NOTE_CHARS, SESSION_PAGE } from '../review-batch.mjs';
import { CHECK_AT_ONCE, CHECK_DEFERS, HELD_PAGES, LIST_CAP, LIST_FOLD, PAGE, STORED_MAX, draftRead, draftReplaces, draftWrite } from '../review.mjs';
import { S } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { flushFocus, installDom, settled } from './fake-dom.mjs';
import { CONTRACT, errorSample, sample } from './review-contract.mjs';
import { EDIT, FLOW_D, FLOW_E, HUB1, HUB2, KEY, PROJECT, REQ_A, browserData, cardOn, countOf, draftOf, edgeRow, entriesOf, focusOn, focused, gets, kinds, lane, like, linesOf, memory, model,
  mount, namesOf, opened, prepareIn, press, seen, shownButtons, stored, storedReplaces, storedWhole, trayOf } from './review-standin.mjs';

const sessionLines = (ui) => ui.root.querySelectorAll('button.rv-session');
const lineOf = (ui, id) => sessionLines(ui).find((button) => button.dataset.session === id);
const openOf = (ui, id) => ui.row(id).querySelector('button.rv-open');

// --- the stand-in DOM -----------------------------------------------------------------------------------
// A list of the tray asked `querySelectorAll(...).indexOf(...)` when one of its lines went while it had the
// keyboard: an Array in the stand-in DOM, a TypeError in a browser, where the list then stayed as it was.
test('the page gets the list a browser gives: inside a listener querySelectorAll answers a NodeList (walked, counted, indexed; no Array methods), a test reads an Array', async (t) => {
  const dom = installDom();
  t.after(() => dom.remove());
  const box = dom.el('ul');
  const lines = [dom.el('li'), dom.el('li')];
  box.append(...lines);
  const button = dom.el('button');
  const got = {};
  button.addEventListener('click', async () => {
    got.inside = box.querySelectorAll('li');
    got.one = box.querySelector('li');
    await settled();
    got.later = box.querySelectorAll('li');
  });
  await button.click();
  assert.equal(Array.isArray(got.inside), false, 'what the page asks for in a listener is no Array');
  assert.deepEqual(['indexOf', 'map', 'filter', 'find', 'some', 'slice'].filter((name) => name in got.inside), [], 'and has none of its methods, as a NodeList has none');
  assert.equal(got.inside.length, 2);
  assert.deepEqual([got.inside[0], got.inside[1], got.inside.item(1), got.inside.item(2)], [lines[0], lines[1], lines[1], null]);
  assert.deepEqual([...got.inside], lines, 'it can be walked and spread');
  const each = [];
  got.inside.forEach((line, at) => each.push([line, at]));
  assert.deepEqual(each, [[lines[0], 0], [lines[1], 1]]);
  assert.equal(got.one, lines[0], 'querySelector is as ever');
  assert.ok(Array.isArray(got.later), 'after the listener waited, and in a test, the list is an Array to read the page with');
  assert.deepEqual(box.querySelectorAll('li').map((line) => lines.indexOf(line)), [0, 1]);
});

// --- the keyboard ---------------------------------------------------------------------------------------
// The stand-in DOM keeps the focus on a control that was hidden or switched off until a frame passes
// (flushFocus, which focusOn calls), as a browser does: a rule that asks "is the focus on the body?"
// right after hiding gets "no" and would leave the keyboard on the body one frame later.
test('a batch opened from the list of batches or from a row, and [All batches]: the keyboard goes to the card and back to the batch that was open', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_b2', decision: 'reject', revision: 1 }] });
  const ui = await opened(t, { world, project: EDIT, hash: '#review/view/batched' });
  ui.screen.openRoute(['view', 'batched']);
  await ui.server.flush();
  const card = ui.root.querySelector('.rv-card');
  const body = globalThis.document.body;

  const line = lineOf(ui, first.id);
  line.focus();
  await line.click(); // Enter on a batch of the list
  assert.equal(ui.root.querySelector('.rv-sessions').hidden, true);
  assert.equal(globalThis.document.activeElement === body, false);
  assert.ok(focusOn(card), 'the list of batches is hidden with the keyboard in it: the card has it before the next frame');
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, first.id);
  assert.ok(focusOn(card), 'and still when the card is drawn');

  const back = cardOn(ui).querySelector('button.rv-cardback');
  back.focus();
  await back.click(); // [All batches]
  assert.ok(focusOn(lineOf(ui, first.id)), 'the batch whose card was open has the keyboard, not the page body');
  assert.deepEqual(sessionLines(ui).map((button) => button.getAttribute('tabindex')), sessionLines(ui).map((button) => (button === lineOf(ui, first.id) ? '0' : '-1')), 'and it is the stop for Tab');
  await ui.server.flush();
  assert.ok(focusOn(lineOf(ui, first.id)), 'also after the list was read again');

  const link = ui.row('e_b2').querySelector('button.rv-batchlink');
  link.focus();
  await link.click(); // the batch link of a held row
  assert.ok(focusOn(card), 'the row went with the keyboard on its link: the card has it');
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, second.id);
  assert.ok(focusOn(card));

  // Back and Forward of the browser: the address changes, the screen opens what it names.
  ui.screen.openRoute(['view', 'batched']); // Back from the card
  assert.ok(focusOn(lineOf(ui, second.id)) || focusOn(ui.root.querySelector('.rv-sessions')), 'Back from a card: the list of batches has the keyboard');
  await ui.server.flush();
  assert.ok(focusOn(lineOf(ui, second.id)), 'on the batch that was open');
  ui.screen.openRoute(['batch', second.id]); // Forward to it
  assert.ok(focusOn(card), 'Forward to a card: the card');
  await ui.server.flush();
  assert.ok(focusOn(card));
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']); // Back to a lane
  assert.ok(focusOn(ui.screen.listBox), 'Back from a card to a lane: the list');
  await ui.server.flush();
  assert.notEqual(focused(), body);
  assert.ok(ui.screen.listBox.contains(focused()));

  // The keyboard that is not in a part that goes stays where it is.
  const lane = ui.root.querySelector('button.rv-lane');
  lane.focus();
  ui.screen.openRoute(['batch', first.id]);
  await ui.server.flush();
  assert.equal(focused().dataset.lane, lane.dataset.lane, 'a lane is not hidden by a card in a wide window: nothing is taken from it');
  ui.page.narrow = true; // one column at a time: the card takes the place of the lanes
  ui.screen.pick({ kind: 'batch', id: second.id });
  assert.ok(focusOn(card), 'in a narrow window the lanes go: the card has the keyboard');

  // A card opened by its address: the list of batches was never read. [All batches] gives the keyboard to
  // the box of the list while it is read, and to the batch that was open when its line is there.
  const direct = await opened(t, { world, project: EDIT, hash: `#review/batch/${first.id}` });
  direct.screen.openRoute(['batch', first.id]);
  await direct.server.flush();
  const away = cardOn(direct).querySelector('button.rv-cardback');
  away.focus();
  await away.click();
  assert.ok(focusOn(direct.root.querySelector('.rv-sessions')), 'no line yet: the box of the batches');
  await direct.server.flush();
  assert.ok(focusOn(lineOf(direct, first.id)), 'the list is here: the batch whose card was open');
});

test('[Save defers] switches itself off when it has recorded all: the keyboard goes to the selected row that is left, else to the list', async (t) => {
  const ui = await opened(t, { project: EDIT });
  const { save } = trayOf(ui);
  const body = globalThis.document.body;
  await ui.toggle('e_c3', 'defer').click();
  save.focus();
  let pressed = press(ui, save);
  await settled();
  assert.ok(focusOn(save), 'while the request is on its way the button keeps the keyboard');
  await ui.server.answer(ui.server.posts()[0]);
  await pressed;
  assert.equal(save.disabled, true, 'nothing is left to record');
  assert.equal(globalThis.document.activeElement === save, false, 'the keyboard was taken from the button before the browser drops it');
  assert.notEqual(focused(), body);
  assert.ok(ui.screen.listBox.contains(focused()));
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_a1', 'e_b2']);
  assert.ok(focusOn(openOf(ui, 'e_a1')), 'the list was read again: the row that is selected now');

  // Nothing is left in the list: the list itself.
  await ui.toggle('e_a1', 'defer').click();
  await ui.toggle('e_b2', 'defer').click();
  save.focus();
  pressed = press(ui, save);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(ui.ids(), []);
  assert.ok(focusOn(ui.screen.listBox), 'no row is left: the list has the keyboard');
  assert.deepEqual(ui.server.posts().map((call) => call.body.items.map((item) => item.edgeId)), [['e_c3'], ['e_a1', 'e_b2']]);
});

test('the rows go under the keyboard because another list is read (the lane on screen ran out, no lane is left, Back or Forward): the list keeps the keyboard, and the row selected next takes it', async (t) => {
  // '#review' shows the first lane that has rows left. Two lanes have: L2 → L1 (three rows) and L3 → L1 (one).
  const world = model();
  world.queue = world.queue.filter((row) => row.type !== 'related_to');
  world.lanes = world.lanes.slice(0, 3);
  const ui = await opened(t, { project: EDIT, world });
  const { save } = trayOf(ui);
  const body = globalThis.document.body;
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1', 'e_b2']);
  // The whole lane on screen is deferred and recorded: the numbers then say that it has nothing left, and
  // the same address shows the next lane. The rows that go had the keyboard ([Save defers] switched itself off).
  for (const id of ['e_c3', 'e_a1', 'e_b2']) await ui.toggle(id, 'defer').click();
  save.focus();
  let pressed = press(ui, save);
  await settled();
  world.lanes[0].remaining = 0; // what the server counts once the record is written
  await ui.server.answer(ui.server.posts()[0]);
  await pressed;
  assert.ok(ui.screen.listBox.contains(focused()), 'the button is off: the keyboard is in the list');
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_d4'], 'the next lane is on screen');
  assert.notEqual(focused(), body, 'the rows went under the keyboard and it did not fall to the page');
  assert.ok(focusOn(openOf(ui, 'e_d4')), 'the row that is selected now has it');

  // The last Edge of the last lane: no list is read any more, the list says that nothing is waiting.
  await ui.toggle('e_d4', 'defer').click();
  save.focus();
  pressed = press(ui, save);
  await settled();
  world.lanes[1].remaining = 0;
  await ui.server.flush();
  await pressed;
  await ui.server.flush();
  assert.deepEqual(ui.ids(), []);
  assert.equal(ui.screen.listBox.textContent, S.review.empty.top);
  assert.ok(focusOn(ui.screen.listBox), 'no row is left anywhere: the list has the keyboard');

  // Back or Forward leads to another lane while the keyboard is on a row.
  const other = await opened(t, { project: EDIT });
  openOf(other, 'e_a1').focus();
  other.screen.openRoute(['pair', 'L3-L1', 'depends_on']);
  await settled();
  assert.equal(other.server.waiting('/api/find').length, 1, 'the list of that lane is on its way');
  assert.ok(focusOn(other.screen.listBox), 'meanwhile the list has the keyboard');
  await other.server.flush();
  assert.deepEqual(other.ids(), ['e_d4']);
  assert.ok(focusOn(openOf(other, 'e_d4')), 'and hands it to the row that is selected when the rows are here');
  // The keyboard that left the list meanwhile is not pulled back into it.
  openOf(other, 'e_d4').focus();
  other.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  const lane = other.root.querySelectorAll('button.rv-lane')[0];
  lane.focus();
  await other.server.flush();
  assert.deepEqual(other.ids(), ['e_c3', 'e_a1', 'e_b2']);
  assert.ok(focusOn(lane), 'the viewer moved on: the keyboard stays where it was put');
});

test('the answer of [Prepare batch] comes while the keyboard is elsewhere: in the list, in the note field, in a column a narrow window hides', async (t) => {
  for (const where of ['row', 'pager-less list box', 'note', 'lanes of a narrow window', 'lanes of a wide window']) {
    const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'], ['e_b2', 'reject'])) });
    const { prepare } = trayOf(ui);
    const card = ui.root.querySelector('.rv-card');
    prepare.focus();
    const pressed = press(ui, prepare);
    await settled();
    const lane = ui.root.querySelector('button.rv-lane');
    if (where === 'row') openOf(ui, 'e_c3').focus();
    if (where === 'pager-less list box') ui.screen.listBox.focus();
    if (where === 'note') {
      await ui.toggle('e_c3', 'reject').click(); // a decision of its own: the note field is on
      ui.root.querySelector('#rv-note').focus();
    }
    if (where.startsWith('lanes')) {
      ui.page.narrow = where === 'lanes of a narrow window';
      if (ui.page.narrow) ui.screen.setPane('lanes');
      lane.focus();
    }
    assert.notEqual(focused(), prepare, where);
    await ui.server.flush();
    await pressed;
    assert.equal(cardOn(ui).dataset.session, ui.world.sessions[0].id, where);
    flushFocus();
    if (where === 'lanes of a wide window') {
      // The lanes are drawn anew with the summary that is read after the request: the lane that took the place of the one in focus has it.
      assert.deepEqual([focused().dataset.lane, focused() !== lane, ui.root.contains(focused())], [lane.dataset.lane, true, true], 'the lanes stay beside the card: the keyboard stays on its lane');
    } else assert.ok(focusOn(card), `${where}: what had the keyboard is hidden or switched off by the card, which takes it`);
    assert.deepEqual(kinds(ui.storage), where === 'note' ? [['e_c3', 'reject']] : []);
  }
});

test('the note field that has the keyboard is not switched off when its decision goes: it stays, read-only and empty, until the keyboard leaves it', async (t) => {
  const ui = await opened(t, { project: EDIT });
  const note = ui.root.querySelector('#rv-note');
  await ui.toggle('e_c3', 'confirm').click();
  note.focus();
  assert.ok(focusOn(note));
  ui.screen.draft.delete('e_c3'); // the decision went (another window took it back)
  ui.screen.drawTray();
  assert.ok(focusOn(note), 'the keyboard is not handed to the row or to the list, whose keys act');
  assert.deepEqual([note.disabled, note.getAttribute('readonly'), note.value], [false, '', '']);
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.noteOff, 'info']);
  ui.screen.drawTray();
  assert.equal(ui.page.toasts.filter(([text]) => text === S.review.noteOff).length, 1, 'the toast is shown once');
  openOf(ui, 'e_c3').focus(); // the keyboard leaves the field
  await note.fire('blur');
  assert.deepEqual([note.disabled, note.getAttribute('readonly')], [true, null], 'now it is switched off');
  // The decision is back while the field still has the keyboard: the field is its note again.
  await ui.toggle('e_c3', 'confirm').click();
  note.focus();
  ui.screen.draft.delete('e_c3');
  ui.screen.drawTray();
  assert.equal(note.getAttribute('readonly'), '');
  await ui.toggle('e_c3', 'reject').click();
  assert.deepEqual([note.disabled, note.getAttribute('readonly')], [false, null]);
  note.value = 'again';
  await note.fire('input');
  assert.deepEqual(stored(ui.storage).map((item) => [item.edgeId, item.decision, item.note]), [['e_c3', 'reject', 'again']]);
});

// --- what is locked while a request is on its way ---------------------------------------------------------
// Another window of the same browser: it writes the draft it has into the storage both share, and this
// window hears of it (the "storage" event).
const otherWindow = (ui, entries, replaces = null) => {
  ui.storage.data.set(KEY, JSON.stringify({ version: 1, entries, ...(replaces ? { replaces } : {}) }));
  for (const heard of ui.storage.listeners) heard({ key: KEY, newValue: ui.storage.data.get(KEY), storageArea: ui.storage });
};
const shared = (initial = {}) => browserData(initial).open();
const entryOf = (edgeId, decision, revision = 1, note = '', names = {}) => ({ edgeId, decision, revision, note, ...names });

test('while [Prepare batch] is on its way the decisions it carries cannot be changed in this window: their buttons, the keys, the note and [Remove] do nothing, the row says why, and other Edges stay free', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'seen in the spec'])) });
  const { prepare, note, noteSaid } = trayOf(ui);
  const list = ui.root.querySelector('.rv-list');
  await openOf(ui, 'e_a1').click(); // the row is selected: the note field is its note, the evidence its evidence
  await ui.rest();
  const pressed = press(ui, prepare);
  await settled();

  const row = ui.row('e_a1');
  const line = row.querySelector('.rv-sending');
  assert.equal(row.classList.contains('sending'), true);
  assert.deepEqual([line.hidden, line.textContent, line.getAttribute('role')], [false, S.review.sendingRow.prepare, 'status'], 'the row says that it is being prepared');
  for (const button of row.querySelectorAll('.rv-decide button')) {
    assert.deepEqual([button.disabled, button.getAttribute('aria-disabled'), button.getAttribute('aria-describedby')], [false, 'true', line.id],
      'the buttons look switched off and say why; they are not disabled, so the keyboard can stay on them');
  }
  const confirm = ui.toggle('e_a1', 'confirm');
  confirm.focus();
  await confirm.click(); // the pressed decision pressed again would take it back
  await ui.toggle('e_a1', 'reject').click();
  await ui.toggle('e_a1', 'defer').click();
  assert.ok(focusOn(confirm), 'the keyboard is where it was');
  for (const key of ['c', 'r', 'd']) await list.fire('keydown', { key, target: openOf(ui, 'e_a1') });
  // The evidence panel of that Edge: the same buttons, the same keys.
  const panel = ui.root.querySelector('.rv-evidence');
  const said = panel.querySelector('#rv-evsending');
  assert.deepEqual([said.hidden, said.textContent], [false, S.review.sendingRow.prepare]);
  for (const button of panel.querySelectorAll('.rv-decide button')) {
    assert.deepEqual([button.getAttribute('aria-disabled'), button.getAttribute('aria-describedby')], ['true', 'rv-evsending']);
    await button.click();
  }
  for (const key of ['c', 'r', 'd']) await panel.fire('keydown', { key, target: panel });
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'seen in the spec' }], 'no press and no key changed the decision');
  // Its note: the field is read-only (not switched off: it may have the keyboard) and says why.
  note.focus();
  assert.deepEqual([note.disabled, note.getAttribute('readonly'), noteSaid.textContent], [false, '', S.review.sendingRow.prepare]);
  note.value = 'another note';
  await note.fire('input');
  assert.deepEqual([note.value, stored(ui.storage)[0].note], ['seen in the spec', 'seen in the spec'], 'what was typed is not kept: the note is on its way as it was');
  assert.ok(focusOn(note));
  // Nothing takes the decision out of the draft meanwhile.
  ui.screen.dropEntry('e_a1');
  ui.screen.dropEntries(['e_a1']);
  await ui.root.querySelector('button.rv-clearbtn').click();
  assert.equal(ui.root.querySelector('button.rv-clearbtn').getAttribute('aria-disabled'), 'true');
  assert.equal(ui.root.querySelector('button.rv-clearyes').closest('[hidden]') !== null, true, '[Clear draft] does not ask while a request is on its way');
  ui.screen.clearArmed = true;
  ui.screen.clearDraft();
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm']]);

  // Decisions on other Edges stay possible, and are kept for the next batch.
  assert.equal(ui.row('e_b2').classList.contains('sending'), false);
  assert.equal(ui.toggle('e_b2', 'reject').getAttribute('aria-disabled'), null);
  await ui.toggle('e_b2', 'reject').click();
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm'], ['e_b2', 'reject']]);

  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'reject']]);
  assert.deepEqual(ui.server.posts().map((call) => call.body.decisions.map((item) => item.edgeId)), [['e_a1']]);
});

test('[Defer the whole lane] leaves out the Edges whose decision is on its way, also when another window took that decision out of the draft meanwhile', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: shared() });
  ui.screen.openRoute(['pair', 'L3-L2', 'related_to']);
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_f6', 'e_e5']);
  await ui.toggle('e_f6', 'confirm').click();
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  otherWindow(ui, []); // the other window took the decision back while it was on its way
  assert.equal(ui.screen.draft.has('e_f6'), false);
  assert.equal(ui.row('e_f6').classList.contains('sending'), true, 'the request still carries it: its row stays locked');
  const whole = ui.root.querySelector('button.rv-deferlane').click();
  await ui.server.flush(ui.server.posts()[0]);
  await whole;
  assert.deepEqual(kinds(ui.storage), [['e_e5', 'defer']], 'the lane is deferred without the Edge that is being prepared');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.laneDeferred(1, 1), 'info']);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_e5', 'defer']]);
});

test('[Prepare batch] answered 200 after another window changed a decision of the batch: the Edge still leaves the draft, and the card says above its table what was changed after the press', async (t) => {
  const world = model();
  const names = (id) => namesOf(world.queue.find((row) => row.id === id));
  const ui = await opened(t, { project: EDIT, world, storage: shared(draftOf(['e_a1', 'confirm', 1, '', names('e_a1')], ['e_c3', 'reject', 1, 'first note', names('e_c3')], ['e_b2', 'confirm'], ['e_d4', 'reject'])) });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  // While the request is on its way another window: rejects e_a1, writes another note for e_c3, takes e_b2 back, and decides e_f6.
  otherWindow(ui, [entryOf('e_a1', 'reject', 1, '', names('e_a1')), entryOf('e_c3', 'reject', 1, 'second note', names('e_c3')), entryOf('e_d4', 'reject'), entryOf('e_f6', 'defer')]);
  await ui.server.flush();
  await pressed;
  const batch = world.sessions[0];
  assert.deepEqual(batch.decisions.map((row) => [row.edgeId, row.decision, row.note]), [['e_a1', 'confirm', null], ['e_c3', 'reject', 'first note'], ['e_b2', 'confirm', null], ['e_d4', 'reject', null]],
    'the batch holds what was sent');
  assert.deepEqual(kinds(ui.storage), [['e_f6', 'defer']], 'the batch holds those Edges now: what the draft said of them last is taken out, the other decision stays');
  const box = cardOn(ui).querySelector('.rv-changed');
  const C = S.review.changedAfter;
  assert.equal(box.getAttribute('role'), 'note');
  assert.equal(box.querySelector('strong').textContent, C.title.prepare(3));
  assert.equal(box.querySelector('.note').textContent, C.note.prepare);
  assert.match(C.note.prepare, /\[Prepare again\]/, 'and how such a decision can still be changed');
  assert.deepEqual(box.querySelectorAll('.rv-changedlist li').map((item) => [item.dataset.edge, item.textContent]), [
    ['e_a1', `PRD-002 → BIZ-001 · ${C.sent(S.review.decision.confirm)} · ${C.last(S.review.decision.reject)}`],
    ['e_c3', `PRD-001 → BIZ-001 · ${C.sent(S.review.decision.reject)} · ${C.lastNote}`],
    ['e_b2', `e_b2 · ${C.sent(S.review.decision.confirm)} · ${C.lastNone}`]], 'each Edge by the keys of its Nodes (by its id when the draft had none), what was sent, and what the draft said last');
  const table = cardOn(ui).querySelector('.rv-tablewrap');
  const parts = cardOn(ui).childNodes;
  assert.equal(parts.indexOf(box), parts.indexOf(table) - 1, 'directly above the table of the decisions');
  // It is said as long as this window shows that card, and on no other card.
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(cardOn(ui).querySelector('.rv-changed strong').textContent, C.title.prepare(3));
  const other = prepareIn(world, { decisions: [{ edgeId: 'e_e5', decision: 'confirm', revision: 1 }] });
  ui.screen.openRoute(['batch', other.id]);
  await ui.server.flush();
  assert.equal(cardOn(ui).querySelector('.rv-changed'), null);
});

test('[Save defers] answered 200 after another window changed a defer: the item still leaves the draft, and the tray says once what was changed after the press', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: shared(draftOf(['e_a1', 'defer', 1, 'later'], ['e_b2', 'defer'], ['e_c3', 'confirm'])) });
  const { save, sent } = trayOf(ui);
  assert.equal(sent.hidden, true);
  save.focus();
  const pressed = press(ui, save);
  await settled();
  // The row of a defer that is on its way says so, in the words of that request.
  assert.equal(ui.row('e_a1').querySelector('.rv-sending').textContent, S.review.sendingRow.defers);
  assert.equal(ui.row('e_c3').classList.contains('sending'), false, 'a decision the request does not carry is free');
  await ui.toggle('e_a1', 'confirm').click();
  assert.deepEqual(ui.pressed('e_a1'), ['defer'], 'locked like the decisions of a batch');
  otherWindow(ui, [entryOf('e_a1', 'confirm', 1, 'later'), entryOf('e_b2', 'defer'), entryOf('e_c3', 'confirm')]); // the other window confirmed e_a1 instead
  await ui.server.flush();
  await pressed;
  assert.deepEqual(ui.server.posts()[0].body.items.map((item) => [item.edgeId, item.action]), [['e_a1', 'defer'], ['e_b2', 'defer']]);
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm']], 'the record holds e_a1 as deferred: the decision the draft had for it last is taken out');
  const C = S.review.changedAfter;
  assert.equal(sent.hidden, false);
  assert.equal(sent.getAttribute('role'), 'status');
  assert.equal(sent.querySelector('strong').textContent, C.title.defers(1));
  assert.equal(sent.querySelector('.note').textContent, C.note.defers);
  assert.deepEqual(sent.querySelectorAll('.rv-changedlist li').map((item) => [item.dataset.edge, item.textContent]), [['e_a1', `e_a1 · ${C.sent(S.review.decision.defer)} · ${C.last(S.review.decision.confirm)}`]]);
  // Read: the viewer says so, and it is gone.
  const ok = sent.querySelector('button.rv-changedok');
  ok.focus();
  await ok.click();
  assert.equal(sent.hidden, true);
  assert.notEqual(focused(), globalThis.document.body, 'the button went with the keyboard on it: the keyboard is not lost');
  // The next press starts without it.
  await ui.toggle('e_c3', 'defer').click();
  const again = press(ui, save);
  await ui.server.flush();
  await again;
  assert.equal(sent.hidden, true);
});

test('after a refusal, an error or an answer that never comes nothing is locked and the draft is as the viewer left it', async (t) => {
  for (const [kind, end] of [['prepare', 'refused'], ['prepare', 'failed'], ['prepare', 'lost'], ['defers', 'refused'], ['defers', 'lost']]) {
    const ui = await opened(t, { project: EDIT, storage: shared(draftOf(['e_a1', kind === 'prepare' ? 'confirm' : 'defer', 1, 'note'], ['e_b2', kind === 'prepare' ? 'reject' : 'defer'])) });
    const { prepare, save, note } = trayOf(ui);
    const pressed = press(ui, kind === 'prepare' ? prepare : save);
    await settled();
    const [post] = ui.server.posts();
    assert.equal(ui.row('e_a1').classList.contains('sending'), true, `${kind} ${end}`);
    // Meanwhile another window changes a decision of the request; this window's own change of another Edge is kept too.
    otherWindow(ui, [entryOf('e_a1', 'reject', 1, 'note'), entryOf('e_b2', kind === 'prepare' ? 'reject' : 'defer')]);
    await ui.toggle('e_c3', 'reject').click();
    const left = [['e_a1', 'reject'], ['e_b2', kind === 'prepare' ? 'reject' : 'defer'], ['e_c3', 'reject']];
    if (end === 'refused') await ui.server.refuse(post, like(errorSample('decisions that cannot be prepared').body.error, { blocked: [{ edgeId: 'e_b2', reason: 'missing' }] }));
    if (end === 'failed') await ui.server.refuse(post, { code: 'INTERNAL_ERROR', message: 'the server failed' }, 500);
    if (end === 'lost') await ui.server.lose(post, { carried: false });
    await ui.server.flush();
    await pressed;
    assert.deepEqual(kinds(ui.storage), left, `${kind} ${end}: the draft is as it was left: nothing was taken out, nothing put back`);
    for (const id of ['e_a1', 'e_b2', 'e_c3']) {
      const row = ui.row(id);
      assert.equal(row.classList.contains('sending'), false, `${kind} ${end}: ${id}`);
      assert.equal(row.querySelector('.rv-sending').hidden, true);
      assert.deepEqual(row.querySelectorAll('.rv-decide button').map((button) => button.getAttribute('aria-disabled')), [null, null, null]);
    }
    assert.equal(note.getAttribute('readonly'), null);
    assert.equal(trayOf(ui).refused.hidden, false, `${kind} ${end}: and the tray says what happened`);
    await ui.toggle('e_a1', 'confirm').click(); // the decision can be changed again
    assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
    assert.equal(ui.server.posts().length, 1, `${kind} ${end}: nothing is sent again by itself`);
  }
});

test('every request of the tab that writes tells the page when it is over, whatever came of it, and not before', async (t) => {
  for (const [kind, end] of [['prepare', 'done'], ['prepare', 'refused'], ['prepare', 'lost'], ['defers', 'done'], ['defers', 'failed'], ['defers', 'lost']]) {
    const ui = await opened(t, { project: EDIT, storage: shared(draftOf(['e_a1', kind === 'prepare' ? 'confirm' : 'defer'])) });
    let told = 0;
    ui.screen.onWrite = () => { told += 1; }; // app.mjs: Home and the open list are read again when they are shown next
    const { prepare, save } = trayOf(ui);
    const pressed = press(ui, kind === 'prepare' ? prepare : save);
    await settled();
    const [post] = ui.server.posts();
    assert.deepEqual([told, ui.screen.posting], [0, kind], `${kind} ${end}: nothing is told while the request is on its way`);
    if (end === 'done') await ui.server.answer(post);
    if (end === 'refused') await ui.server.refuse(post, like(errorSample('decisions that cannot be prepared').body.error, { blocked: [{ edgeId: 'e_a1', reason: 'missing' }] }));
    if (end === 'failed') await ui.server.refuse(post, { code: 'INTERNAL_ERROR', message: 'the server failed' }, 500);
    if (end === 'lost') await ui.server.lose(post, { carried: true }); // no answer came, and the request was carried out
    await ui.server.flush();
    await pressed;
    assert.deepEqual([told, ui.screen.posting], [1, null], `${kind} ${end}: told once, when the press is over`);
  }
  // A screen that is handed no listener (the stand-in page of the other tests) ends its presses as before.
  const plain = await opened(t, { project: EDIT, storage: shared(draftOf(['e_a1', 'defer'])) });
  const pressed = press(plain, trayOf(plain).save);
  await plain.server.flush();
  await pressed;
  assert.equal(plain.screen.posting, null);
});

// --- a request whose answer does not come -----------------------------------------------------------------
// What the page asked for from a moment on, each request as "METHOD path" (a list with its view).
const since = (ui, from) => ui.server.calls.slice(from).map((call) => `${call.method} ${call.path}${call.params && call.params.view ? ` ${call.params.view}` : ''}`);
const F = S.review.refused;

test('no answer came to [Prepare batch] and the batch was prepared: the work folder is read again before anything is said, then the card opens and the draft is settled as after a 200', async (t) => {
  for (const how of ['NETWORK', 'TIMEOUT', 502]) {
    const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'seen in the spec'], ['e_c3', 'reject'], ['e_b2', 'defer'])) });
    const { prepare, why, refused } = trayOf(ui);
    prepare.focus();
    const pressed = press(ui, prepare);
    await settled();
    const [post] = ui.server.posts();
    const before = ui.server.calls.length;
    await ui.server.lose(post, { carried: true, how });
    // Nothing is said yet: the line of the button says that the work folder is read again, and the decisions stay locked.
    assert.deepEqual([refused.hidden, why.textContent, prepare.getAttribute('aria-busy')], [true, F.lost.reading, 'true'], String(how));
    assert.equal(ui.row('e_a1').classList.contains('sending'), true);
    assert.deepEqual(ui.page.toasts, []);
    await ui.server.flush();
    await pressed;
    const batch = ui.world.sessions[0];
    assert.equal(cardOn(ui).dataset.session, batch.id, `${how}: the card of the batch that holds exactly what was sent`);
    assert.equal(ui.nav.hash, `#review/batch/${batch.id}`);
    assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']], 'the draft is settled as after a 200');
    assert.deepEqual(ui.page.toasts, [[F.lost.prepared(batch.hash8), 'info']], 'the page says that no answer came but the batch was prepared');
    assert.equal(refused.hidden, true);
    assert.ok(focusOn(ui.root.querySelector('.rv-card')));
    assert.equal(ui.server.posts().length, 1, 'the request is not sent a second time');
    // The second reading: the numbers, the list on screen, the batches, and the card of the one batch that could be it;
    // then, as in every reading with a draft, which Edges the batches hold.
    assert.deepEqual(since(ui, before).sort(), ['GET /api/find batched', 'GET /api/find queue', 'GET /api/review/sessions', `GET /api/review/sessions/${batch.id}`, 'GET /api/review/summary'], String(how));
  }
});

test('no answer came to [Prepare batch] and no batch holds what was sent: the head is "No answer came", never "not prepared", and the draft is as it was', async (t) => {
  const world = model();
  // Four batches of other windows that look alike in the list: one confirm each, open, replacing nothing.
  world.queue.push(...['e_x1', 'e_x2', 'e_x3', 'e_x4'].map((id) => edgeRow(id, FLOW_E, HUB2)));
  for (const id of ['e_x1', 'e_x2', 'e_x3', 'e_x4']) prepareIn(world, { decisions: [{ edgeId: id, decision: 'confirm', revision: 1 }] });
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm', 1, 'a note'], ['e_b2', 'defer'])) });
  const { prepare, why, refused } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  const before = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: false });
  await ui.server.flush();
  await pressed;
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.notEqual(F.lost.title, F.title.prepare);
  assert.equal(refused.textContent.includes(F.title.prepare), false, 'nothing says that the batch was not prepared: the page does not know more than it read');
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.lost.prepare);
  assert.equal(refused.querySelector('.rv-said'), null, 'the server said nothing');
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'a note' }, { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }], 'the draft is as it was');
  assert.equal(ui.nav.hash, '#review', 'and the viewer is where the decisions are');
  assert.equal(ui.row('e_a1').classList.contains('sending'), false);
  assert.deepEqual([prepare.disabled, prepare.getAttribute('aria-disabled'), why.textContent], [false, null, S.review.prepareWhy.ready(1)], 'pressing again is the viewer\'s own retry');
  assert.ok(focusOn(refused));
  assert.equal(ui.server.posts().length, 1);
  assert.equal(gets(ui, '/api/review/sessions/').length, LOST_SESSIONS, 'of the batches that could be the one, the cards of the first few are read, and no more');
  assert.equal(since(ui, before).filter((line) => line.startsWith('GET')).length, since(ui, before).length, 'the second reading only reads');
  assert.ok(since(ui, before).length <= 4 + LOST_SESSIONS, since(ui, before).join(', '));
  // The viewer's own retry prepares the batch; the refusal goes.
  const again = press(ui, prepare);
  await ui.server.flush();
  await again;
  assert.equal(refused.hidden, true);
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']]);
});

test('a decision that is on its way is not asked about one by one when the model is read again meanwhile; a refusal has it compared then', async (t) => {
  const world = model();
  const names = namesOf(world.queue.find((row) => row.id === 'e_f6'));
  const ui = await opened(t, { project: EDIT, world, hash: '#review/pair/L2-L1/depends_on', storage: memory(draftOf(['e_f6', 'confirm', 1, '', names])) });
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']); // a lane that does not show the drafted Edge
  await ui.server.flush();
  const asked = () => gets(ui, '/api/review/edges/e_f6').length;
  assert.equal(ui.row('e_f6'), undefined);
  assert.equal(asked(), 1, 'the drafted Edge the list does not show was compared with the server once');
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  const [post] = ui.server.posts();
  ui.screen.show(true); // "model changed" while the request is on its way
  await ui.server.flush(post);
  assert.equal(asked(), 1, 'its answer takes the Edge out of the draft, or its refusal has it compared: nothing is asked meanwhile');
  await ui.server.refuse(post, { code: 'GUI_BUSY', message: 'the GUI is preparing another change' }, 423);
  await pressed;
  await ui.server.flush();
  assert.equal(asked(), 2, 'refused: the decision is still in the draft and is compared with this reading');
  assert.deepEqual(kinds(ui.storage), [['e_f6', 'confirm']]);
  assert.deepEqual([trayOf(ui).prepare.disabled, trayOf(ui).why.textContent], [false, S.review.prepareWhy.ready(1)]);
});

test('no answer came to [Prepare batch] and the second reading fails too: the page says that the server cannot be reached and that it does not know; the draft is as it was', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'], ['e_c3', 'reject'])) });
  const { prepare, refused } = trayOf(ui);
  const pressed = press(ui, prepare);
  await settled();
  await ui.server.lose(ui.server.posts()[0], { carried: true });
  await ui.server.fail(ui.server.waiting('/api/review/sessions')[0], 'NETWORK'); // the list of batches cannot be read
  await ui.server.flush();
  await pressed;
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.lost.unreachable);
  assert.match(F.lost.unreachable, /not known/);
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm'], ['e_c3', 'reject']], 'the request was carried out, but the page could not see its batch: nothing leaves the draft on a guess');
  assert.equal(ui.server.posts().length, 1);
  assert.equal(prepare.getAttribute('aria-disabled'), null, 'nothing is locked');
  // What the page could read says the rest: the Edges are in a batch now, with the decisions of the draft, and are not sent again.
  assert.deepEqual(linesOf(trayOf(ui).held).map((item) => item.dataset.edge), ['e_a1', 'e_c3']);
  assert.ok(linesOf(trayOf(ui).held).every((item) => item.textContent.includes(S.review.heldSame)));
  assert.deepEqual([prepare.disabled, trayOf(ui).why.textContent], [true, S.review.prepareWhy.apart]);
});

test('no answer came to a [Prepare batch] that was to replace a batch: the batch that replaces it is the one looked for, and the replacing is over when it is found', async (t) => {
  const world = model();
  const old = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }, { edgeId: 'e_c3', decision: 'reject', revision: 1 }] });
  const ui = await opened(t, { project: EDIT, world });
  ui.screen.openRoute(['batch', old.id]);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  await ui.server.flush();
  assert.deepEqual(storedReplaces(ui.storage), { id: old.id, hash8: old.hash8, edgeIds: ['e_a1', 'e_c3'], leftOut: [],
    holds: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }, { edgeId: 'e_c3', decision: 'reject', revision: 1, note: '' }] });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.equal(ui.server.posts()[0].body.supersedes, old.id);
  await ui.server.lose(ui.server.posts()[0], { carried: true, how: 'TIMEOUT' });
  await ui.server.flush();
  await pressed;
  const fresh = world.sessions[0];
  assert.deepEqual([fresh.supersedes, old.state, cardOn(ui).dataset.session], [old.id, 'superseded', fresh.id]);
  assert.deepEqual([stored(ui.storage), storedReplaces(ui.storage)], [[], null], 'the draft is settled and replaces nothing any more');
  assert.equal(trayOf(ui).replace.hidden, true);
  assert.deepEqual(ui.page.toasts.at(-1), [F.lost.prepared(fresh.hash8), 'info']);
});

test('no answer came to [Save defers]: what is in force now is compared with what was sent, and the draft is settled or kept accordingly', async (t) => {
  // The request was carried out: the items are in force and leave the draft.
  let ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'defer', 1, 'later'], ['e_b2', 'defer'], ['e_c3', 'confirm'])) });
  let tray = trayOf(ui);
  tray.save.focus();
  let pressed = press(ui, tray.save);
  await settled();
  let before = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: true });
  assert.deepEqual([tray.refused.hidden, tray.defersWhy.textContent], [true, F.lost.reading], 'nothing is said before the work folder was read again');
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm']]);
  assert.deepEqual(ui.page.toasts, [[F.lost.defersSaved(2), 'info']]);
  assert.equal(tray.refused.hidden, true);
  assert.equal(ui.server.posts().length, 1);
  assert.notEqual(focused(), globalThis.document.body);
  assert.deepEqual(since(ui, before).sort(), ['GET /api/find deferred', 'GET /api/find queue', 'GET /api/review/summary'], 'the numbers, the list on screen and the deferred list');
  assert.deepEqual(gets(ui, '/api/find').at(-1).params, { kind: 'suggested_edges', view: 'deferred', limit: PAGE, offset: 0, pair: 'L2-L1', type: 'depends_on' },
    'entries stored without their lane: the lane the rows of this reading gave');

  // The request never arrived: nothing is in force, everything stays.
  ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'defer', 1, 'later', namesOf(model().queue[1])], ['e_b2', 'defer', 1, '', namesOf(model().queue[2])])) });
  tray = trayOf(ui);
  tray.save.focus();
  pressed = press(ui, tray.save);
  await settled();
  before = ui.server.calls.length;
  await ui.server.lose(ui.server.posts()[0], { carried: false, how: 504 });
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'defer'], ['e_b2', 'defer']]);
  assert.equal(tray.refused.hidden, false);
  assert.equal(tray.refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(tray.refused.querySelector('.rv-refusedwhy').textContent, F.lost.defers);
  assert.equal(tray.refused.textContent.includes(F.title.defers), false);
  assert.ok(focusOn(tray.refused));
  assert.deepEqual(gets(ui, '/api/find').at(-1).params, { kind: 'suggested_edges', view: 'deferred', limit: PAGE, offset: 0, pair: 'L2-L1', type: 'depends_on' },
    'entries that know their lane: that lane of the deferred list is enough');
  assert.equal(ui.server.posts().length, 1);

  // The second reading fails too.
  ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'defer'])) });
  tray = trayOf(ui);
  pressed = press(ui, tray.save);
  await settled();
  await ui.server.lose(ui.server.posts()[0], { carried: true });
  for (let round = 0; round < 5; round += 1) for (const call of ui.server.waiting()) await ui.server.fail(call, 'NETWORK');
  await pressed;
  assert.equal(tray.refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(tray.refused.querySelector('.rv-refusedwhy').textContent, F.lost.unreachable);
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'defer']], 'nothing leaves the draft on a guess');
});

test('no answer came to [Save defers] and the work folder shows a part of it: the tray says how many are in force and how many stay', async (t) => {
  const world = model();
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'defer', 1, '', namesOf(world.queue[1])], ['e_b2', 'defer', 1, '', namesOf(world.queue[2])])) });
  const tray = trayOf(ui);
  const pressed = press(ui, tray.save);
  await settled();
  const [post] = ui.server.posts();
  // Another window deferred e_a1 meanwhile; this window's request never arrived.
  world.deferred.push({ ...world.queue[1], defer: { note: null, recordedAt: '2026-11-10T01:30:00.123456Z' } });
  world.queue = world.queue.filter((row) => row.id !== 'e_a1');
  await ui.server.lose(post, { carried: false });
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']], 'what is in force as it was sent leaves the draft; the other stays');
  assert.equal(tray.refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(tray.refused.querySelector('.rv-refusedwhy').textContent, F.lost.defersSome(1, 1));
});

test('no answer came to [Abandon]: the card is read again and shows what the batch is now', async (t) => {
  const B = S.review.batch;
  const start = async () => {
    const world = model();
    const batch = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1 }] });
    const ui = await opened(t, { project: EDIT, world });
    ui.screen.openRoute(['batch', batch.id]);
    await ui.server.flush();
    await cardOn(ui).querySelector('button.rv-abandon').click();
    const yes = cardOn(ui).querySelector('button.rv-abandonyes');
    yes.focus();
    const pressed = press(ui, yes);
    await settled();
    return { ui, batch, pressed, before: ui.server.calls.length };
  };
  // The request was carried out.
  let run = await start();
  await run.ui.server.lose(run.ui.server.posts()[0], { carried: true });
  await run.ui.server.flush();
  await run.pressed;
  assert.equal(cardOn(run.ui).dataset.state, 'abandoned');
  assert.equal(cardOn(run.ui).querySelector('.rv-cardnotice'), null);
  assert.deepEqual(run.ui.page.toasts, [[F.lost.abandoned, 'info']]);
  assert.deepEqual(since(run.ui, run.before).sort(), [`GET /api/review/sessions/${run.batch.id}`, 'GET /api/review/summary'], 'the card, read once, and the numbers that follow a change of the work folder');
  assert.notEqual(focused(), globalThis.document.body);
  assert.equal(countOf(run.ui, 'batched'), '0');

  // The request never arrived: the batch is as it was, and the card says so.
  run = await start();
  await run.ui.server.lose(run.ui.server.posts()[0], { carried: false, how: 'TIMEOUT' });
  await run.ui.server.flush();
  await run.pressed;
  assert.equal(cardOn(run.ui).dataset.state, 'open');
  const notice = cardOn(run.ui).querySelector('.rv-cardnotice');
  assert.equal(notice.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(notice.querySelector('.rv-refusedwhy').textContent, F.lost.abandon(B.states.open));
  assert.equal(notice.textContent.includes(F.title.abandon), false);
  assert.equal(run.ui.server.posts().length, 1);
  assert.equal(cardOn(run.ui).querySelector('.rv-abandonask'), null, 'the question is closed: [Abandon] asks again');
  assert.ok(cardOn(run.ui).querySelector('button.rv-abandon'));

  // The second reading fails too.
  run = await start();
  await run.ui.server.lose(run.ui.server.posts()[0], { carried: true });
  for (const call of run.ui.server.waiting()) await run.ui.server.fail(call, 'NETWORK');
  await run.pressed;
  const unknown = cardOn(run.ui).querySelector('.rv-cardnotice');
  assert.equal(unknown.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(unknown.querySelector('.rv-refusedwhy').textContent, F.lost.unreachableAbandon);
  assert.equal(cardOn(run.ui).dataset.state, 'open', 'the card is as it was last read');
});

// --- [Save defers]: more than one request takes, a full folder, what is in force -----------------------------
// A model with `count` more suggested Edges in a lane the first page does not show, and a draft that defers them all.
function manyDefers(count) {
  const world = model();
  const ids = Array.from({ length: count }, (_, at) => `e_m${String(at).padStart(4, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2)));
  return { world, ids, storage: memory(draftOf(...ids.map((id) => [id, 'defer']))) };
}

test('[Save defers] with more defers than one request takes: the hint says so before the press, the requests go one after the other in the order of the draft, and each settles its items when its answer is here', async (t) => {
  const { world, ids, storage } = manyDefers(1200);
  const ui = await opened(t, { project: EDIT, world, storage });
  const { save, defersWhy, prepare } = trayOf(ui);
  assert.equal(DEFER_MAX, 1000);
  assert.deepEqual([save.disabled, save.textContent, defersWhy.textContent], [false, S.review.saveDefers(1200), S.review.defersWhy.several(1200, 2)]);
  save.focus();
  const pressed = press(ui, save);
  await settled();
  assert.deepEqual(ui.server.posts().map((call) => call.body.items.length), [1000], 'one request at a time');
  assert.deepEqual(ui.server.posts()[0].body.items.map((item) => item.edgeId), ids.slice(0, 1000));
  await ui.server.answer(ui.server.posts()[0]);
  assert.equal(stored(ui.storage).length, 200, 'the items of the first request left the draft when its answer came');
  assert.deepEqual(ui.server.posts().map((call) => call.body.items.length), [1000, 200]);
  assert.deepEqual(ui.server.posts()[1].body.items.map((item) => item.edgeId), ids.slice(1000), 'the rest, in the order of the draft');
  assert.deepEqual([save.getAttribute('aria-busy'), save.textContent, prepare.getAttribute('aria-disabled')], ['true', S.review.savingDefers, null], 'the press is not over');
  assert.equal(ui.screen.posting, 'defers');
  assert.ok(focusOn(save));
  await ui.server.flush();
  await pressed;
  assert.equal(ui.storage.data.has(KEY), false, 'the draft is empty');
  assert.equal(ui.server.posts().length, 2);
  assert.equal(world.records, 2, 'each request is a record of its own');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.defersSaved(1200, 0), 'info']);
  assert.equal(trayOf(ui).refused.hidden, true);
});

test('the second request of a [Save defers] is refused: what the first recorded stays recorded, the rest stays in the draft, and the tray says how many of each', async (t) => {
  const { world, ids, storage } = manyDefers(1200);
  const ui = await opened(t, { project: EDIT, world, storage });
  const { save, refused } = trayOf(ui);
  const pressed = press(ui, save);
  await settled();
  await ui.server.answer(ui.server.posts()[0]);
  world.missing.add(ids[1100]); // an Edge of the second request left the model meanwhile
  await ui.server.flush();
  await pressed;
  assert.equal(ui.server.posts().length, 2, 'the refusal ends the press: nothing is sent after it');
  assert.equal(stored(ui.storage).length, 200);
  assert.deepEqual(stored(ui.storage).map((item) => item.edgeId), ids.slice(1000));
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.defersPart, 'not "the defers were not recorded": a part of them was');
  assert.equal(refused.querySelector('.rv-recorded').textContent, S.review.defersPart(1000, 200));
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.defers(1));
  assert.deepEqual(linesOf(refused).map((item) => item.dataset.edge), [ids[1100]]);
  assert.equal(world.records, 1);
  // A first request that is refused recorded nothing: the head says so as before, and the second request is not sent.
  const other = manyDefers(1001);
  const plain = await opened(t, { project: EDIT, world: other.world, storage: other.storage });
  other.world.missing.add(other.ids[0]);
  const again = press(plain, trayOf(plain).save);
  await plain.server.flush();
  await again;
  assert.deepEqual(plain.server.posts().map((call) => call.body.items.length), [1000], 'the first refusal ends the press');
  assert.equal(stored(plain.storage).length, 1001);
  assert.equal(other.world.records || 0, 0);
  assert.equal(trayOf(plain).refused.querySelector('.rv-refusedtitle').textContent, F.title.defers);
  assert.equal(trayOf(plain).refused.querySelector('.rv-recorded'), null);
});

test('no answer came to the second request of a [Save defers]: the press ends there, and the tray says what the requests before recorded', async (t) => {
  const { world, ids, storage } = manyDefers(1002);
  const ui = await opened(t, { project: EDIT, world, storage });
  const { save, refused } = trayOf(ui);
  const pressed = press(ui, save);
  await settled();
  await ui.server.answer(ui.server.posts()[0]);
  await ui.server.lose(ui.server.posts()[1], { carried: false });
  await ui.server.flush();
  await pressed;
  assert.equal(ui.server.posts().length, 2);
  assert.deepEqual(stored(ui.storage).map((item) => item.edgeId), ids.slice(1000));
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.lost.title);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.lost.defers);
  assert.equal(refused.querySelector('.rv-recorded').textContent, S.review.defersPart(1000, 2));
});

test('[Save defers] refused because the folder of the records is full: the tray says so with the folder, the draft stays, and nothing is sent again by itself', async (t) => {
  const world = model();
  world.defersFull = true;
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'defer', 1, 'later'], ['e_b2', 'defer'])) });
  const { save, refused } = trayOf(ui);
  save.focus();
  const pressed = press(ui, save);
  await ui.server.flush();
  await pressed;
  ui.timers.run();
  await ui.server.flush();
  const said = errorSample('defers that cannot be saved because the folder holds too many records').body.error;
  assert.equal(ui.server.posts().length, 1, 'a request that writes is never retried by the page');
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.defers);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.code.DEFERS_FULL(said.files, said.limit));
  assert.equal(refused.querySelector('code.rv-fullfolder').textContent, said.folder, 'the folder is named, as text');
  assert.ok(refused.querySelector('.rv-said').textContent.includes(said.message));
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'defer', revision: 1, note: 'later' }, { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }]);
  assert.deepEqual([save.disabled, save.getAttribute('aria-disabled')], [false, null], 'the button is on again: once old records are removed the viewer presses it');
  assert.ok(focusOn(refused));
  for (const strings of [S, KO]) assert.match(strings.review.refused.code.DEFERS_FULL(5000, 5000), /5000/);
});

test('a defer leaves the draft when the answer says that it is in force as it was sent; one that is not stays, and the page says so', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'defer'], ['e_b2', 'defer'], ['e_c3', 'defer'])) });
  const pressed = press(ui, trayOf(ui).save);
  await settled();
  const [post] = ui.server.posts();
  const said = ui.server.said(post); // the record is written
  assert.deepEqual(said.result.inForce.map((item) => [item.edgeId, item.deferred]), [['e_a1', true], ['e_b2', true], ['e_c3', true]]);
  said.result.inForce[1].deferred = false; // a later record of another window put e_b2 back before the answer was made
  post.done = true;
  post.resolve(said);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']], 'what is not in force as sent is not taken out of the draft');
  assert.deepEqual(ui.page.toasts.at(-1), [`${S.review.defersSaved(3, 0)} ${S.review.defersKept(1)}`, 'info']);
  assert.equal(ui.server.posts().length, 1);
});

// --- [Prepare again]: the decisions put back can be changed or taken back -----------------------------------
// A work folder with two batches: `mine` (a confirm with a note, a reject and a reopen) and `theirs`.
function twoBatches() {
  const world = model();
  const mine = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }, { edgeId: 'e_a1', decision: 'reject', revision: 1 },
    { edgeId: 'e_r1', decision: 'reopen', revision: 1 }] });
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  return { world, mine, theirs };
}
const buttonsOf = (ui, id) => ui.row(id).querySelectorAll('.rv-decide button').map((button) => button.dataset.decision);

test('after [Prepare again] the rows of that batch in "In batches" are marked as in the draft again and can be decided like queue rows, without Defer; rows of other batches have no buttons', async (t) => {
  const { world, mine } = twoBatches();
  const ui = await opened(t, { project: EDIT, world, hash: `#review/batch/${mine.id}` });
  ui.screen.openRoute(['batch', mine.id]);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  const { replace, prepare } = trayOf(ui);
  // The tray's note about the batch being replaced has a link to those rows.
  const link = replace.querySelector('button.rv-replacerows');
  assert.deepEqual([link.textContent, link.getAttribute('title')], [S.review.replaceRows, S.review.replaceRowsTitle]);
  link.focus();
  await link.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.deepEqual(ui.ids().sort(), ['e_a1', 'e_c3', 'e_d4', 'e_r1']);
  // Marked, with the buttons a queue row of its status has, without Defer; what the draft holds is pressed.
  for (const id of ['e_c3', 'e_a1', 'e_r1']) {
    const mark = ui.row(id).querySelector('.rv-restored');
    assert.deepEqual([mark.textContent, mark.getAttribute('title')], [S.review.restoredRow, S.review.restoredRowTitle], id);
    assert.equal(ui.row(id).querySelector('.rv-decide').hidden, false);
  }
  assert.deepEqual([buttonsOf(ui, 'e_c3'), buttonsOf(ui, 'e_a1'), buttonsOf(ui, 'e_r1')], [['confirm', 'reject'], ['confirm', 'reject'], ['reopen']]);
  assert.deepEqual([ui.pressed('e_c3'), ui.pressed('e_a1'), ui.pressed('e_r1')], [['confirm'], ['reject'], ['reopen']]);
  // A row another batch holds stays as it was: no mark, no button.
  assert.equal(ui.row('e_d4').querySelector('.rv-restored'), null);
  assert.deepEqual([buttonsOf(ui, 'e_d4'), ui.row('e_d4').querySelector('.rv-decide').hidden], [[], true]);
  ui.screen.decide(world.batched.find((row) => row.id === 'e_d4'), 'confirm');
  assert.equal(ui.screen.draft.has('e_d4'), false, 'and no decision can be made on it');

  // Changed by a press: the other decision; the note stays with the Edge.
  await ui.toggle('e_c3', 'reject').click();
  assert.deepEqual(stored(ui.storage).find((item) => item.edgeId === 'e_c3'), { edgeId: 'e_c3', decision: 'reject', revision: 1, note: 'n1' });
  // The keys C and R work on the selected row; D does nothing here.
  const list = ui.root.querySelector('.rv-list');
  await openOf(ui, 'e_a1').click();
  await list.fire('keydown', { key: 'c', target: openOf(ui, 'e_a1') });
  assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
  await list.fire('keydown', { key: 'd', target: openOf(ui, 'e_a1') });
  assert.deepEqual(kinds(ui.storage).sort(), [['e_a1', 'confirm'], ['e_c3', 'reject'], ['e_r1', 'reopen']], 'a defer is not one of them: the batch that holds the Edge is the one being replaced');
  await list.fire('keydown', { key: 'r', target: openOf(ui, 'e_a1') });
  assert.deepEqual(ui.pressed('e_a1'), ['reject']);
  // The evidence panel of such a row has the same buttons, and the same keys.
  await ui.rest();
  const panel = ui.root.querySelector('.rv-evidence');
  assert.deepEqual(panel.querySelectorAll('.rv-decide button').map((button) => [button.dataset.decision, button.getAttribute('aria-pressed')]), [['confirm', 'false'], ['reject', 'true']]);
  await panel.fire('keydown', { key: 'c', target: panel });
  assert.deepEqual(ui.pressed('e_a1'), ['confirm']);
  await openOf(ui, 'e_d4').click();
  await ui.rest();
  assert.deepEqual(panel.querySelectorAll('.rv-decide button'), [], 'the evidence of a row another batch holds has none');

  // Taken back: the pressed decision pressed again. The tray says how many decisions of the old batch will not be in the new one.
  assert.equal(replace.querySelector('.rv-takenback'), null);
  const pressedOne = ui.toggle('e_a1', 'confirm');
  pressedOne.focus();
  await pressedOne.click();
  assert.deepEqual(kinds(ui.storage).sort(), [['e_c3', 'reject'], ['e_r1', 'reopen']]);
  assert.equal(replace.querySelector('.rv-takenback').textContent, S.review.takenBack(1));
  assert.match(S.review.takenBack(1), /returns to the queue when the old batch is replaced/);
  assert.deepEqual(buttonsOf(ui, 'e_a1'), ['confirm', 'reject'], 'the row can still be decided again');
  assert.ok(focusOn(pressedOne), 'the keyboard stays on the button');
  assert.deepEqual(storedReplaces(ui.storage).edgeIds, ['e_c3', 'e_a1', 'e_r1']);

  // The new batch holds the changed decision, not the one taken back, and replaces the old one.
  const pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_c3', decision: 'reject', revision: 1, note: 'n1' }, { edgeId: 'e_r1', decision: 'reopen', revision: 1, note: null }], supersedes: mine.id });
  await ui.server.flush();
  await pressed;
  assert.equal(mine.state, 'superseded');
  assert.deepEqual(world.sessions[0].decisions.map((row) => [row.edgeId, row.decision]), [['e_c3', 'reject'], ['e_r1', 'reopen']]);
  assert.ok(world.queue.some((row) => row.id === 'e_a1'), 'the Edge whose decision was taken back is in the queue again');
  assert.equal(storedReplaces(ui.storage), null);
});

test('every decision [Prepare again] put back is taken back in "In batches": nothing is replaced any more, the rows lose their buttons, and the page says so', async (t) => {
  const { world, mine } = twoBatches();
  const ui = await opened(t, { project: EDIT, world, hash: `#review/batch/${mine.id}`, storage: memory(draftOf(['e_b2', 'confirm'])) });
  ui.screen.openRoute(['batch', mine.id]);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  await trayOf(ui).replace.querySelector('button.rv-replacerows').click();
  await ui.server.flush();
  await ui.toggle('e_c3', 'confirm').click();
  await ui.toggle('e_a1', 'reject').click();
  assert.equal(trayOf(ui).replace.querySelector('.rv-takenback').textContent, S.review.takenBack(2));
  assert.equal(trayOf(ui).replace.hidden, false);
  const last = ui.toggle('e_r1', 'reopen');
  last.focus();
  await last.click();
  assert.equal(storedReplaces(ui.storage), null, 'a batch is only replaced by decisions taken from it');
  assert.equal(trayOf(ui).replace.hidden, true);
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.replaceEnded, 'info']);
  for (const id of ['e_c3', 'e_a1', 'e_r1']) {
    assert.equal(ui.row(id).querySelector('.rv-restored'), null, id);
    assert.deepEqual([buttonsOf(ui, id), ui.row(id).querySelector('.rv-decide').hidden], [[], true], id);
  }
  assert.notEqual(focused(), globalThis.document.body, 'the button that was pressed is gone: the keyboard is not');
  assert.ok(ui.row('e_r1').contains(focused()), 'it is on the row');
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'confirm']], 'the viewer\'s own decision stays');
  for (const strings of [S, KO]) assert.ok(strings.review.replaceEnded.length > 0);
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_b2', decision: 'confirm', revision: 1, note: null }] }, 'and the next batch replaces nothing');
  await ui.server.flush();
  await pressed;
  assert.equal(mine.state, 'open');
});

// --- notes ------------------------------------------------------------------------------------------------
test('what a note cannot hold is taken out wherever the note enters the page, and the line under the field says what was taken out or cut', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'kept\ud800 from\udc00 before'], ['e_b2', 'defer', 1, 'a\udfffdefer']))});
  const { note, noteSaid } = trayOf(ui);
  const counter = ui.root.querySelector('.rv-notecount');
  assert.deepEqual([ui.screen.draft.get('e_a1').note, ui.screen.draft.get('e_b2').note], ['kept from before', 'adefer'], 'a note read from the stored draft, of a decision and of a defer');
  await openOf(ui, 'e_a1').click();
  assert.equal(note.value, 'kept from before');
  assert.deepEqual([noteSaid.getAttribute('aria-live'), note.getAttribute('aria-describedby'), noteSaid.textContent], ['polite', noteSaid.id, '']);
  // Typed, or pasted: the characters go, and the line says how many.
  note.value = 'typed\ud800 with\udbff two';
  await note.fire('input');
  assert.deepEqual([note.value, stored(ui.storage)[0].note, noteSaid.textContent], ['typed with two', 'typed with two', S.review.noteFitted(2, 0, NOTE_CHARS)]);
  // 600 characters put in at once are cut to what a note takes: the counter is not the only sign.
  note.value = `${'x'.repeat(599)}\ud800`;
  await note.fire('input');
  assert.deepEqual([note.value.length, counter.textContent, noteSaid.textContent], [NOTE_CHARS, S.review.noteCount(NOTE_CHARS, NOTE_CHARS), S.review.noteFitted(1, 599 - NOTE_CHARS, NOTE_CHARS)]);
  assert.equal(stored(ui.storage)[0].note.length, NOTE_CHARS);
  for (const strings of [S, KO]) {
    assert.ok(strings.review.noteFitted(0, 110, 490).includes('110') && strings.review.noteFitted(0, 110, 490).includes('490'));
    assert.ok(strings.review.noteFitted(3, 0, 490).includes('3'));
  }
  // The line is about the text last put into this Edge's note: it goes with the next text that fits, and is not said of another row.
  await openOf(ui, 'e_c3').click();
  assert.equal(noteSaid.textContent, '');
  await openOf(ui, 'e_a1').click();
  assert.equal(noteSaid.textContent, S.review.noteFitted(1, 599 - NOTE_CHARS, NOTE_CHARS));
  note.value = 'short';
  await note.fire('input');
  assert.deepEqual([note.value, noteSaid.textContent, stored(ui.storage)[0].note], ['short', '', 'short']);
});

test('a note the server still refuses: the row of that decision is marked and says why, the keyboard goes to it, and the mark goes when the note is changed', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_c3', 'confirm', 1, 'fine'], ['e_a1', 'reject', 1, 'a note the server does not take'])) });
  const { prepare, refused, note } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body.decisions.map((item) => item.edgeId), ['e_c3', 'e_a1']);
  const said = like(errorSample('a note that is refused').body.error, { at: { list: 'decisions', index: 1, field: 'note' } });
  await ui.server.refuse(ui.server.posts()[0], said, 400);
  await pressed;
  await ui.server.flush();
  const line = (id) => ui.row(id).querySelector('.rv-rowblocked');
  assert.deepEqual([line('e_a1').hidden, line('e_a1').textContent, line('e_c3').hidden], [false, S.review.noteRefusedRow, true], 'the row of the decision sent at that place, and no other');
  assert.ok(focusOn(openOf(ui, 'e_a1')), 'the keyboard is on that row');
  assert.equal(ui.screen.selected, 'e_a1');
  assert.equal(note.value, 'a note the server does not take', 'and the note field is its note');
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.prepare);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.code.NOTE_REFUSED);
  assert.deepEqual(linesOf(refused).map((item) => [item.dataset.edge, item.textContent.startsWith(`e_a1: ${S.review.noteRefusedRow}`)]), [['e_a1', true]]);
  assert.ok(refused.querySelector('.rv-said').textContent.includes(said.message), 'the server\'s own sentence (which character, where) is under it');
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm'], ['e_a1', 'reject']], 'nothing left the draft');
  // The note is changed: what the server said is not about it any more.
  note.value = 'another note';
  await note.fire('input');
  assert.equal(line('e_a1').hidden, true);
  assert.equal(refused.hidden, true);
  assert.equal(ui.server.posts().length, 1, 'nothing is sent again by itself');
});

test('a refused note of a decision whose row is not on the page shown: the tray names the Edge with a link that opens its lane with the row selected', async (t) => {
  const world = model();
  const names = namesOf(world.queue.find((row) => row.id === 'e_f6'));
  const ui = await opened(t, { project: EDIT, world, hash: '#review/pair/L2-L1/depends_on', storage: memory(draftOf(['e_f6', 'defer', 1, 'later', names])) });
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  await ui.server.flush();
  const { save, refused } = trayOf(ui);
  save.focus();
  const pressed = press(ui, save);
  await settled();
  await ui.server.refuse(ui.server.posts()[0], like(errorSample('a note that is refused').body.error, { at: { list: 'items', index: 0, field: 'note' } }), 400);
  await pressed;
  await ui.server.flush();
  assert.ok(focusOn(refused), 'no row to go to: the refusal has the keyboard');
  const [line] = linesOf(refused);
  assert.equal(line.textContent.startsWith(`UX-001 → PRD-001: ${S.review.noteRefusedRow}`), true, 'the Edge by the keys of its Nodes');
  const link = line.querySelector('button.rv-rowlink');
  assert.equal(link.getAttribute('title'), S.review.openRow);
  await link.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/pair/L3-L2/related_to');
  assert.equal(ui.screen.selected, 'e_f6');
  assert.ok(focusOn(openOf(ui, 'e_f6')));
  assert.deepEqual([ui.row('e_f6').querySelector('.rv-rowblocked').hidden, ui.row('e_f6').querySelector('.rv-rowblocked').textContent], [false, S.review.noteRefusedRow]);
});

// --- the Edges of the tray's lists by name -----------------------------------------------------------------
test('a draft entry keeps the two Node keys and the lane of the row it was decided on, and nothing else; what is stored of them is checked when it is read', async (t) => {
  const ui = await opened(t, { project: EDIT });
  await ui.toggle('e_a1', 'confirm').click();
  ui.root.querySelector('#rv-note').value = 'a note';
  await ui.root.querySelector('#rv-note').fire('input');
  assert.deepEqual(storedWhole(ui.storage), [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'a note', from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' }],
    'no title, no path, no evidence');
  // From the evidence panel: the same.
  await openOf(ui, 'e_c3').click();
  await ui.rest();
  await ui.root.querySelector('.rv-evidence .rv-decide button.rv-d-reject').click();
  assert.deepEqual(storedWhole(ui.storage)[1], { edgeId: 'e_c3', decision: 'reject', revision: 1, note: '', from: 'PRD-001', to: 'BIZ-001', lane: 'L2-L1-depends_on' });

  // What a stored entry says of its names is taken only in the shape and the length the page writes.
  const read = (names) => {
    const [entry] = [...draftRead(memory({ [KEY]: JSON.stringify({ version: 1, entries: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '', ...names }] }) }), KEY).values()];
    const { edgeId, decision, revision, note, ...kept } = entry;
    return kept;
  };
  assert.deepEqual(read({ from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' }), { from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' });
  assert.deepEqual(read({}), {}, 'an entry stored by an earlier page has none, and is still a decision');
  assert.deepEqual(read({ from: 'k'.repeat(80), to: 'BIZ-001' }), { from: 'k'.repeat(80), to: 'BIZ-001' });
  assert.deepEqual(read({ from: 'k'.repeat(81), to: 'BIZ-001', lane: 'L2-L1-depends_on' }), { lane: 'L2-L1-depends_on' }, 'a key longer than the page writes: neither key');
  assert.deepEqual(read({ from: 'PRD-002', lane: 'L2-L1-depends_on' }), { lane: 'L2-L1-depends_on' }, 'one key alone names no Edge');
  assert.deepEqual(read({ from: { key: 'x' }, to: 7, lane: ['L2-L1-depends_on'] }), {});
  for (const lane of ['L2-L1', 'L9-L1-depends_on', 'L2-L1-depends_on/../x', '#review/batch/x', 'L2-L1-unknown_type']) assert.deepEqual(read({ from: 'A', to: 'B', lane }), { from: 'A', to: 'B' }, lane);
  assert.deepEqual(read({ from: 'A', to: 'B', lane: 'L2-L1-depends_on', title: 'Wave picking', path: '/work/app/x.md', evidence: {} }), { from: 'A', to: 'B', lane: 'L2-L1-depends_on' }, 'nothing else is kept');
});

test('the lists of the tray name their Edges by the keys of the two Nodes, as text; an entry stored without them is named by its id', async (t) => {
  const world = model();
  world.queue = world.queue.filter((row) => !['e_a1', 'e_b2', 'e_c3'].includes(row.id)); // decided in a terminal since
  for (const id of ['e_a1', 'e_b2', 'e_c3']) world.missing.add(id);
  const evil = '<img src=x onerror=alert(1)>';
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm', 1, '', { from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' }], ['e_b2', 'reject'],
    ['e_c3', 'confirm', 1, '', { from: evil, to: 'BIZ-001', lane: 'L2-L1-depends_on' }])) });
  const { gone } = trayOf(ui);
  assert.equal(gone.querySelector('.rv-listtitle').textContent, S.review.gone(3));
  const lines = linesOf(gone);
  assert.deepEqual(lines.map((item) => [item.dataset.edge, item.querySelector('.rv-rowname').textContent]), [['e_a1', 'PRD-002 → BIZ-001'], ['e_b2', 'e_b2'], ['e_c3', `${evil} → BIZ-001`]]);
  assert.equal(lines[0].querySelector('.rv-rowname .key').textContent, 'PRD-002 → BIZ-001');
  assert.equal(lines[1].querySelector('.rv-rowname code').textContent, 'e_b2');
  assert.deepEqual(gone.querySelectorAll('img'), [], 'what the storage says is text, never markup');
  assert.deepEqual(lines.map((item) => item.querySelectorAll('button.rv-rowlink').length), [0, 0, 0], 'an Edge that is in no list any more has no row to open');
});

test('"N to check again" is a list: each Edge by its keys with what changed, and a link that opens its lane with the row selected, also when the row is on a later page', async (t) => {
  const world = model();
  const ids = Array.from({ length: 120 }, (_, at) => `e_p${String(at).padStart(3, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2, id === 'e_p110' || id === 'e_p003' ? { revision: 2 } : {})));
  const names = { from: 'UX-002', to: 'BIZ-002', lane: 'L3-L1-depends_on' };
  const ui = await opened(t, { project: EDIT, world, hash: '#review/pair/L2-L1/depends_on', storage: memory(draftOf(['e_p110', 'confirm', 1, '', names], ['e_p003', 'reject', 1, '', names], ['e_a1', 'confirm'])) });
  ui.screen.openRoute(['pair', 'L2-L1', 'depends_on']);
  await ui.server.flush();
  const { check, prepare, why } = trayOf(ui);
  assert.equal(check.hidden, false);
  assert.equal(check.querySelector('.rv-listtitle').textContent, S.review.toCheck(2));
  assert.equal(check.querySelector('.note').textContent, S.review.toCheckNote);
  assert.deepEqual(linesOf(check).map((item) => [item.dataset.edge, item.textContent]), [
    ['e_p110', `UX-002 → BIZ-002 · ${S.review.decision.confirm} · ${S.review.toCheckWhy(1, 2)} ${S.review.remove}`],
    ['e_p003', `UX-002 → BIZ-002 · ${S.review.decision.reject} · ${S.review.toCheckWhy(1, 2)} ${S.review.remove}`]]);
  assert.deepEqual([prepare.disabled, why.textContent], [true, S.review.prepareWhy.check(2)]);
  // The link of the first line: its lane, and the page its row is on.
  const before = gets(ui, '/api/find').length;
  const link = linesOf(check)[0].querySelector('button.rv-rowlink');
  link.focus();
  await link.click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/pair/L3-L1/depends_on');
  assert.deepEqual(gets(ui, '/api/find').slice(before).filter((call) => call.params.view === 'queue').map((call) => call.params.offset), [0, PAGE, 2 * PAGE], 'the pages are turned until the row is there');
  assert.equal(ui.screen.selected, 'e_p110');
  assert.ok(focusOn(openOf(ui, 'e_p110')), 'the row is selected and has the keyboard');
  assert.equal(ui.row('e_p110').querySelector('.rv-check').textContent, S.review.checkAgain);
  // A row that is on the page shown is selected where it is: nothing is read.
  const reads = ui.server.calls.length;
  ui.screen.openRoute(['pair', 'L3-L1', 'depends_on']);
  await ui.server.flush();
  const first = gets(ui, '/api/find').length;
  await linesOf(check)[1].querySelector('button.rv-rowlink').click();
  await ui.server.flush();
  assert.ok(reads <= ui.server.calls.length);
  assert.equal(gets(ui, '/api/find').filter((call) => call.params.view === 'queue').length, gets(ui, '/api/find').slice(0, first).filter((call) => call.params.view === 'queue').length, 'no page is read for a row that is on screen');
  assert.ok(focusOn(openOf(ui, 'e_p003')));
  // An Edge that is not in the lane its entry names any more: the page says so after the last page.
  world.queue = world.queue.filter((row) => row.id !== 'e_p110');
  world.others = [edgeRow('e_p110', FLOW_E, HUB2, { revision: 2 })]; // still a suggested Edge of the model, held by nothing, in no list the page reads (deferred elsewhere)
  await linesOf(check)[0].querySelector('button.rv-rowlink').click();
  await ui.server.flush();
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.seekMiss, 'info']);
  assert.ok(focusOn(ui.screen.listBox) || ui.screen.listBox.contains(focused()), 'the row that had the keyboard went with its page: the list has it, not the page body');
});

// --- a refusal stands as long as it is about something ------------------------------------------------------
test('a refusal that names no Edge goes when none of the decisions that were sent is left in the draft, and when the draft is empty; a busy GUI says what was busy and has the numbers read again', async (t) => {
  const busy = { code: 'GUI_BUSY', message: 'the GUI is preparing another change' };
  const ui = await opened(t, { project: EDIT, storage: shared(draftOf(['e_a1', 'confirm'], ['e_b2', 'reject'])) });
  const { prepare, refused } = trayOf(ui);
  const refuseOnce = async () => {
    const pressed = press(ui, prepare);
    await settled();
    await ui.server.refuse(ui.server.posts().at(-1), busy, 423);
    await pressed;
  };
  const summaries = gets(ui, '/api/review/summary').length;
  await refuseOnce();
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1, 'something else changed the work folder: the numbers are read again, once');
  await ui.server.flush();
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1);
  assert.equal(refused.hidden, false);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.code.GUI_BUSY);
  assert.match(F.code.GUI_BUSY, /Another window or another request of this GUI/);
  assert.match(F.code.GUI_BUSY, /list of batches shows what it made/);
  assert.notEqual(KO.review.refused.code.GUI_BUSY, F.code.GUI_BUSY);
  assert.deepEqual(linesOf(refused), [], 'it names no Edge');
  // Another window prepared one of the two: the refusal is still about the other.
  otherWindow(ui, [entryOf('e_b2', 'reject')]);
  await ui.server.flush();
  assert.equal(refused.hidden, false);
  // The other window took that one too and decided something else: nothing the refusal was about is left.
  otherWindow(ui, [entryOf('e_c3', 'confirm')]);
  await ui.server.flush();
  assert.equal(refused.hidden, true, 'the refusal does not outlive the decisions it was about');
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm']]);

  // The draft becomes empty by the viewer's own hand.
  await refuseOnce();
  await ui.server.flush();
  assert.equal(refused.hidden, false);
  refused.focus();
  await ui.toggle('e_c3', 'confirm').click(); // the decision is taken back
  assert.equal(ui.storage.data.has(KEY), false);
  assert.equal(refused.hidden, true, 'an empty draft has nothing a refusal could be about');
  assert.notEqual(focused(), globalThis.document.body, 'the refusal went with the keyboard on it: the keyboard is not lost');
  assert.equal(ui.server.posts().length, 2, 'nothing was sent again by itself');
});

// --- the lists of the tray ----------------------------------------------------------------------------------
// The controls Tab stops at after `from`, in the order of the document (a control that is hidden, switched off or out of the Tab order is none).
function tabStopsAfter(root, from) {
  const stops = [];
  let passed = false;
  const walk = (node) => {
    if (!node.childNodes || node.hidden) return;
    if (node === from) passed = true;
    const tab = node.getAttribute('tabindex');
    const control = ['button', 'textarea', 'input', 'select', 'a'].includes(node.localName);
    if (passed && node !== from && ((control && !node.disabled && tab !== '-1') || (!control && tab === '0'))) stops.push(node);
    for (const child of node.childNodes) walk(child);
  };
  walk(root);
  return stops;
}

// A lane of `count` suggested Edges and a draft that confirms the first `drafted` of them, with the names of their rows.
function longLane(count, drafted = count, decision = 'confirm') {
  const world = model();
  const ids = Array.from({ length: count }, (_, at) => `e_q${String(at).padStart(3, '0')}`);
  world.queue.push(...ids.map((id) => edgeRow(id, FLOW_E, HUB2)));
  const names = { from: 'UX-002', to: 'BIZ-002', lane: 'L3-L1-depends_on' };
  return { world, ids, names, storage: memory(draftOf(...ids.slice(0, drafted).map((id) => [id, decision, 1, '', names]))) };
}

test('a refusal of fifty decisions: the list shows five lines and "Show all 50", the counts and the buttons stay under it, and a few presses of Tab lead to [Prepare batch]', async (t) => {
  const { world, ids, storage } = longLane(50);
  world.queue.push(edgeRow('e_free', FLOW_D, HUB1));
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  storage.data.set(KEY, JSON.stringify({ version: 1, entries: [...JSON.parse(storage.data.get(KEY)).entries.slice(0, 49), { edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }, { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }] }));
  const ui = await opened(t, { project: EDIT, world, storage, hash: '#review/pair/L3-L1/depends_on' });
  ui.screen.openRoute(['pair', 'L3-L1', 'depends_on']);
  await ui.server.flush();
  const { prepare, refused } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  const blocked = ids.slice(0, 49).map((edgeId) => ({ edgeId, reason: 'overlap', sessionId: theirs.id, sessionState: 'open' }));
  await ui.server.refuse(ui.server.posts()[0], like(errorSample('decisions that cannot be prepared').body.error, { blocked: [...blocked, { edgeId: 'e_a1', reason: 'duplicate' }] }));
  await pressed;
  await ui.server.flush();
  assert.equal(LIST_FOLD, 5);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.prepare(50));
  assert.equal(linesOf(refused).length, LIST_FOLD, 'the first five lines');
  const all = () => refused.querySelector('button.rv-showall');
  assert.deepEqual([all().textContent, all().getAttribute('aria-expanded')], [S.review.showAll(50), 'false']);
  assert.equal(refused.querySelector('.rv-traylines').classList.contains('open'), false);
  // From the refusal, which has the keyboard, to [Prepare batch]: the controls of one line, the two of the list, the note field.
  assert.ok(focusOn(refused));
  const stops = tabStopsAfter(ui.root.querySelector('.rv-tray'), refused);
  const presses = stops.indexOf(prepare) + 1;
  assert.ok(presses >= 1 && presses <= 8, `${presses} presses of Tab: ${stops.slice(0, presses).map((el) => el.className).join(', ')}`);
  assert.deepEqual(stops.slice(0, presses - 1).filter((el) => refused.contains(el)).map((el) => el.className.split(' ').pop()), ['rv-rowlink', 'rv-batchlink', 'rv-unblock', 'rv-showall', 'rv-removeall'],
    'one line of the list is a stop for Tab (the arrow keys walk the lines), then the two controls of the list');
  // The counts and the buttons are no part of what scrolls: they stand in the row under the notes.
  const notes = ui.root.querySelector('.rv-traynotes');
  const row = ui.root.querySelector('.rv-trayrow');
  assert.ok(notes.contains(refused) && !notes.contains(prepare) && row.contains(prepare) && row.contains(trayOf(ui).save) && row.contains(ui.root.querySelector('.rv-counts'))
    && row.contains(ui.root.querySelector('button.rv-clearbtn')));
  // Unfolded: every line, in a region of its own; folded again by the same button, which keeps the keyboard.
  all().focus();
  await all().click();
  assert.equal(linesOf(refused).length, 50);
  assert.deepEqual([all().textContent, all().getAttribute('aria-expanded'), refused.querySelector('.rv-traylines').classList.contains('open')], [S.review.showFewer(LIST_FOLD), 'true', true]);
  assert.ok(focusOn(all()));
  assert.equal(refused.querySelector('.rv-listmore'), null);
  // ↓ walks the lines on the control of the same kind.
  const first = linesOf(refused)[0].querySelector('button.rv-unblock');
  first.focus();
  await refused.querySelector('.rv-traylines').fire('keydown', { key: 'ArrowDown', target: first });
  assert.ok(focusOn(linesOf(refused)[1].querySelector('button.rv-unblock')));
  await all().click();
  assert.equal(linesOf(refused).length, LIST_FOLD);
  // "Remove all 50 from the draft" removes what this list holds, and nothing else; the toast says how many.
  const removeAll = refused.querySelector('button.rv-removeall');
  assert.equal(removeAll.textContent, S.review.removeAll(50));
  removeAll.focus();
  await removeAll.click();
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']], 'the defer the list did not hold stays');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.removedAll(50), 'info']);
  assert.equal(refused.hidden, true, 'no Edge the refusal named is left');
  assert.notEqual(focused(), globalThis.document.body);
  for (const strings of [S, KO]) assert.ok(strings.review.removedAll(50).includes('50') && strings.review.removeAll(50).includes('50') && strings.review.showAll(50).includes('50'));
});

test('a list of the tray longer than the page draws is capped: the rest is counted, and "Remove all" still removes every decision of the list', async (t) => {
  const { world, ids, storage } = manyDefers(LIST_CAP + 100);
  const ui = await opened(t, { project: EDIT, world, storage });
  const { save, refused } = trayOf(ui);
  world.queue = world.queue.filter((row) => !ids.includes(row.id)); // every one of them was decided in a terminal meanwhile
  for (const id of ids) world.missing.add(id);
  const pressed = press(ui, save);
  await ui.server.flush();
  await pressed;
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.defers(600));
  assert.equal(linesOf(refused).length, LIST_FOLD);
  await refused.querySelector('button.rv-showall').click();
  assert.equal(linesOf(refused).length, LIST_CAP, 'no more lines than the page draws');
  assert.equal(refused.querySelector('.rv-listmore').textContent, S.review.listMore(100));
  await refused.querySelector('button.rv-removeall').click();
  assert.equal(ui.storage.data.has(KEY), false, 'all 600, not only the lines that were drawn');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.removedAll(600), 'info']);
});

// --- the tray under a pointer, and a draft larger than the page checks ---------------------------------------
test('the buttons of the tray are the same elements over every redraw: a press that began before a redraw lands, and [Clear draft] asks at the first press', async (t) => {
  const { world, storage } = longLane(120, 120, 'defer');
  const ui = mount(t, { project: EDIT, world, storage });
  ui.screen.show();
  await settled();
  const { prepare, save, unfold, note } = trayOf(ui);
  const clear = ui.root.querySelector('button.rv-clearbtn');
  const [yes, no] = [ui.root.querySelector('button.rv-clearyes'), ui.root.querySelector('button.rv-clearno')];
  // The pointer goes down on [Clear draft] while the page still reads the draft's Edges; answers come and the tray is drawn again and again.
  for (let round = 0; round < 6; round += 1) {
    for (const call of ui.server.waiting().slice(0, 3)) await ui.server.answer(call);
    ui.screen.drawTray();
  }
  assert.ok(ui.server.asked('/api/review/edges/').length > 0, 'the check is under way');
  for (const [name, button] of Object.entries({ prepare, save, unfold, note, clear, yes, no })) {
    assert.equal(ui.root.querySelector(name === 'note' ? '#rv-note' : `button.${button.className.split(' ').pop()}`), button, `${name} is the element it was`);
    assert.equal(ui.root.contains(button), true, name);
  }
  await clear.click(); // the pointer comes up: the click lands on the button it went down on
  assert.equal(ui.root.querySelector('.rv-clearask').textContent, S.review.clearAsk(120), 'the first press asks');
  assert.deepEqual(shownButtons(ui.root.querySelector('.rv-clear')).map((button) => button.className.split(' ').pop()), ['rv-clearyes', 'rv-clearno']);
  ui.screen.drawTray();
  await ui.server.flush();
  assert.equal(yes.closest('[hidden]'), null, 'the question stands while the checks end');
  await yes.click();
  assert.equal(ui.storage.data.has(KEY), false);
  // A line of a list keeps its [Remove] while the list shows the same.
  const again = await opened(t, { project: EDIT, world: (() => { const other = model(); other.queue = other.queue.filter((row) => row.id !== 'e_a1'); other.missing.add('e_a1'); return other; })(),
    storage: memory(draftOf(['e_a1', 'confirm'], ['e_b2', 'reject'])) });
  const remove = linesOf(trayOf(again).gone)[0].querySelector('button.rv-remove');
  again.screen.drawTray();
  await again.toggle('e_c3', 'confirm').click(); // another decision is drawn: the list of the gone is as it was
  assert.equal(linesOf(trayOf(again).gone)[0].querySelector('button.rv-remove'), remove);
  await remove.click();
  assert.deepEqual(kinds(again.storage), [['e_b2', 'reject'], ['e_c3', 'confirm']]);
});

test('the check of the draft is bounded: the decisions one batch holds first, then fifty defers, a few at a time; what is left is said once and checked by the server at the press', async (t) => {
  const world = model();
  const decided = Array.from({ length: 60 }, (_, at) => `e_s${String(at).padStart(3, '0')}`);
  const deferred = Array.from({ length: 70 }, (_, at) => `e_t${String(at).padStart(3, '0')}`);
  world.queue.push(...[...decided, ...deferred].map((id) => edgeRow(id, FLOW_E, HUB2)));
  // The defers stand first in the stored draft: the order of the checks is not the order of the draft.
  const ui = mount(t, { project: EDIT, world, storage: memory(draftOf(...deferred.map((id) => [id, 'defer']), ...decided.map((id) => [id, 'confirm']))) });
  ui.screen.show();
  let most = 0;
  for (let round = 0; round < 400 && (round < 3 || ui.server.waiting().length); round += 1) {
    await settled();
    most = Math.max(most, ui.server.waiting('/api/review/edges/').length);
    for (const call of ui.server.waiting()) await ui.server.answer(call);
  }
  const asked = ui.server.asked('/api/review/edges/').map((call) => call.path.split('/').pop());
  assert.equal(CONTRACT.values.batchMax, 50);
  assert.equal(asked.length, CONTRACT.values.batchMax + CHECK_DEFERS, 'no more requests than that, however large the draft');
  assert.deepEqual(asked.slice(0, 50), decided.slice(0, 50), 'confirm, reject and reopen first: a batch is what compile takes');
  assert.deepEqual(asked.slice(50), deferred.slice(0, CHECK_DEFERS));
  assert.ok(most <= CHECK_AT_ONCE, `${most} at a time`);
  const { skipped } = trayOf(ui);
  assert.deepEqual([skipped.hidden, skipped.textContent, skipped.getAttribute('role')], [false, S.review.unchecked(30), 'status']);
  assert.match(S.review.unchecked(30), /checked by the server when they are sent/);
  assert.notEqual(KO.review.unchecked(30), S.review.unchecked(30));
  // Shown again, the same reading: nothing more is asked. The next reading of the model starts the count anew.
  ui.screen.show();
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/review/edges/').length, 100);
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(ui.server.asked('/api/review/edges/').length, 200);
  assert.equal(skipped.textContent, S.review.unchecked(30));
});

test('a stored draft far larger than the page would write is still read: its lists are capped, the checks stay bounded, and [Clear draft] works at the first press', async (t) => {
  const entries = Array.from({ length: 10000 }, (_, at) => ({ edgeId: `e_h${String(at).padStart(5, '0')}`, decision: at % 2 ? 'defer' : 'confirm', revision: 1, note: '' }));
  const ui = await opened(t, { project: EDIT, storage: memory({ [KEY]: JSON.stringify({ version: 1, entries }) }) });
  assert.equal(ui.screen.draft.size, 10000);
  assert.equal(ui.server.asked('/api/review/edges/').length, CONTRACT.values.batchMax + CHECK_DEFERS, 'a hundred reads, not ten thousand');
  const { gone, skipped } = trayOf(ui);
  assert.equal(gone.querySelector('.rv-listtitle').textContent, S.review.gone(100), 'the Edges the page asked about are not in the model');
  assert.equal(linesOf(gone).length, LIST_FOLD);
  assert.equal(skipped.textContent, S.review.unchecked(9900));
  assert.ok(ui.root.querySelectorAll('.rv-tray li').length <= 3 * LIST_FOLD, 'the tray stays small');
  const clear = ui.root.querySelector('button.rv-clearbtn');
  clear.focus();
  await clear.click();
  assert.equal(ui.root.querySelector('.rv-clearask').textContent, S.review.clearAsk(10000));
  await ui.root.querySelector('button.rv-clearyes').click();
  assert.equal(ui.storage.data.has(KEY), false);
  assert.equal(ui.screen.draft.size, 0);
  assert.equal(gone.hidden, true);
  assert.equal(skipped.hidden, true);
  assert.notEqual(focused(), globalThis.document.body);
});

// --- a drafted decision on an Edge a batch holds --------------------------------------------------------------
test('a drafted decision or defer on an Edge that another batch holds is not sent: it stands in a group of its own, "in batch", with the batch as a link and [Remove]', async (t) => {
  const world = model();
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }, { edgeId: 'e_b2', decision: 'reject', revision: 1 }, { edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const names = (id) => namesOf(world.batched.find((row) => row.id === id));
  // Drafted before that batch was prepared (in another window, or a page load while its request was on its way).
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_d4', 'confirm', 1, '', names('e_d4')], ['e_b2', 'confirm', 1, '', names('e_b2')], ['e_c3', 'defer', 1, '', names('e_c3')],
    ['e_a1', 'reject'], ['e_f6', 'defer'])) });
  const { held, prepare, why, save, defersWhy } = trayOf(ui);
  assert.equal(gets(ui, '/api/find').filter((call) => call.params.view === 'batched').length, 1, 'which Edges the batches hold is read once, with the draft');
  assert.equal(held.hidden, false);
  assert.equal(held.querySelector('.rv-listtitle').textContent, S.review.held(3));
  assert.equal(held.querySelector('.note').textContent, S.review.heldNote);
  const state = S.review.batch.states.open;
  assert.deepEqual(linesOf(held).map((item) => [item.dataset.edge, item.textContent]), [
    ['e_d4', `UX-001 → BIZ-001 · ${S.review.decision.confirm} · ${S.review.heldSame} ${theirs.id} ${S.review.remove}`],
    ['e_b2', `PRD-003 → BIZ-002 · ${S.review.decision.confirm} · ${S.review.heldIn(state)} ${theirs.id} ${S.review.remove}`],
    ['e_c3', `PRD-001 → BIZ-001 · ${S.review.decision.defer} · ${S.review.heldIn(state)} ${theirs.id} ${S.review.remove}`]],
  'the decision the batch itself holds for the Edge is "already prepared in that batch"; another one is "in batch (open)"');
  // Neither button sends them.
  assert.deepEqual([prepare.disabled, why.textContent, save.disabled, defersWhy.textContent], [false, S.review.prepareWhy.ready(1), false, S.review.defersWhy.ready(1)]);
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), [`${S.review.decision.confirm} 0`, `${S.review.decision.reject} 1`, `${S.review.decision.defer} 1`]);
  let pressed = press(ui, save);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body.items.map((item) => item.edgeId), ['e_f6']);
  await ui.server.flush();
  await pressed;
  pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[1].body.decisions.map((item) => item.edgeId), ['e_a1']);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'confirm'], ['e_b2', 'confirm'], ['e_c3', 'defer']], 'they stay in the draft until removed');
  assert.deepEqual([prepare.disabled, why.textContent], [true, S.review.prepareWhy.apart]);
  // The link opens the batch; [Remove] takes one out, "Remove all" the rest.
  await linesOf(held)[0].querySelector('button.rv-batchlink').click();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, theirs.id);
  const remove = linesOf(held)[0].querySelector('button.rv-remove');
  remove.focus();
  await remove.click();
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'confirm'], ['e_c3', 'defer']]);
  assert.ok(held.contains(focused()), 'the keyboard stays in the list');
  await held.querySelector('button.rv-removeall').click();
  assert.equal(ui.storage.data.has(KEY), false);
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.removedAll(2), 'info']);
  assert.equal(held.hidden, true);
});

test('a refusal with "overlap" puts the decision aside at once: the next press sends the others, and the Edge is then listed with the batch that holds it', async (t) => {
  const world = model();
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm'], ['e_b2', 'reject'])) });
  const { prepare, why, refused, held } = trayOf(ui);
  assert.equal(gets(ui, '/api/find').filter((call) => call.params.view === 'batched').length, 0, 'no batch is in the work folder: nothing is asked');
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] }); // another window, since this one read
  const summaries = gets(ui, '/api/review/summary').length;
  let pressed = press(ui, prepare);
  await settled();
  await ui.server.answer(ui.server.posts()[0]); // refused: a batch holds e_a1
  await pressed;
  assert.deepEqual([prepare.disabled, why.textContent], [false, S.review.prepareWhy.ready(1)], 'at once, from what the refusal says: before anything is read again');
  await ui.server.flush();
  assert.equal(refused.hidden, false);
  assert.deepEqual(linesOf(refused).map((item) => item.dataset.edge), ['e_a1'], 'the refusal names the Edge and the batch');
  assert.ok(linesOf(refused)[0].textContent.includes(theirs.id));
  assert.equal(held.hidden, true, 'while the refusal stands the Edge is listed there, once');
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1, 'a batch this window did not know: the numbers are read again');
  assert.deepEqual([prepare.disabled, why.textContent], [false, S.review.prepareWhy.ready(1)], 'without waiting for "model changed": the held decision is not sent again');
  pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[1].body.decisions.map((item) => item.edgeId), ['e_b2']);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm']]);
  assert.equal(refused.hidden, true);
  assert.deepEqual(linesOf(held).map((item) => [item.dataset.edge, item.textContent.includes(S.review.heldIn(S.review.batch.states.open)), item.textContent.includes(theirs.id)]), [['e_a1', true, true]]);
  // The batch is abandoned elsewhere and the model is read again: the decision is one of the draft again.
  world.sessions.find((item) => item.id === theirs.id).state = 'abandoned';
  world.queue.push(...world.batched.filter((row) => row.session.id === theirs.id).map(({ session, ...row }) => row));
  world.batched = world.batched.filter((row) => row.session.id !== theirs.id);
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(held.hidden, true);
  assert.equal(why.textContent, S.review.prepareWhy.ready(1));
});

// --- what [Prepare again] left out, in every window -----------------------------------------------------------
test('the decisions [Prepare again] left out are stored with the batch that is replaced, checked when they are read, and listed in every window and after a page load', async (t) => {
  const id = '20261110T013001Z-00000001';
  const changed = { edgeId: 'e_a1', decision: 'reject', revision: 1, currentRevision: 2, why: 'changed', from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' };
  const gone = { edgeId: 'e_b2', decision: 'confirm', revision: 1, currentRevision: null, why: 'gone' };
  const storedAs = (leftOut, more = {}) => ({ [KEY]: JSON.stringify({ version: 1, entries: [entryOf('e_c3', 'confirm')], replaces: { id, edgeIds: ['e_c3'], leftOut, ...more } }) });
  const read = (leftOut) => draftReplaces(memory(storedAs(leftOut)), KEY).leftOut;
  // Read as the page writes them; anything of another shape is left out, and nothing else is kept.
  assert.deepEqual(read([changed, gone]), [changed, gone]);
  assert.deepEqual(read('e_a1'), []);
  assert.deepEqual(read(undefined), []);
  for (const bad of [null, 'e_a1', { ...changed, edgeId: '<b>e</b>' }, { ...changed, decision: 'defer' }, { ...changed, why: 'because' }, { ...changed, revision: '1' },
    { ...changed, currentRevision: 'two' }, { ...changed, currentRevision: undefined }]) assert.deepEqual(read([bad, gone]), [gone], JSON.stringify(bad));
  assert.deepEqual(read([{ ...changed, from: 'k'.repeat(81), title: 'Wave picking', note: 'a note' }]), [{ edgeId: 'e_a1', decision: 'reject', revision: 1, currentRevision: 2, why: 'changed', lane: 'L2-L1-depends_on' }]);
  assert.equal(read(Array.from({ length: STORED_MAX + 50 }, (_, at) => ({ ...gone, edgeId: `e_n${at}` }))).length, STORED_MAX, 'no more than the page would ever write');

  // A page load between [Prepare again] and [Prepare batch]: the tray lists them again.
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }, { edgeId: 'e_a1', decision: 'reject', revision: 1 }, { edgeId: 'e_b2', decision: 'confirm', revision: 1 }] });
  const mine = (leftOut) => ({ id: batch.id, edgeIds: ['e_c3'], leftOut });
  const storage = shared({ [KEY]: JSON.stringify({ version: 1, entries: [entryOf('e_c3', 'confirm')], replaces: mine([changed, gone]) }) });
  const ui = await opened(t, { project: EDIT, world, storage });
  const { replace } = trayOf(ui);
  const box = () => replace.querySelector('.rv-againbox');
  assert.equal(replace.hidden, false);
  assert.equal(box().querySelector('.rv-listtitle').textContent, S.review.again(2));
  assert.equal(box().querySelector('.note').textContent, S.review.againNote);
  assert.deepEqual(linesOf(box()).map((item) => [item.dataset.edge, item.textContent]), [
    ['e_a1', `PRD-002 → BIZ-001 · ${S.review.decision.reject} · ${S.review.againWhy.changed(1, 2)}`],
    ['e_b2', `e_b2 · ${S.review.decision.confirm} · ${S.review.againWhy.gone}`]], 'each by the keys of its Nodes, or by its id when it was stored without them');
  // Each line opens "In batches", where the batch still holds the Edge.
  await linesOf(box())[0].querySelector('button.rv-rowlink').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.equal(ui.screen.selected, 'e_a1');
  // Another window prepared the batch again with other Edges left out: this window lists what is stored now.
  otherWindow(ui, [entryOf('e_c3', 'confirm')], mine([gone]));
  assert.equal(box().querySelector('.rv-listtitle').textContent, S.review.again(1));
  assert.deepEqual(linesOf(box()).map((item) => item.dataset.edge), ['e_b2']);
  // The replacing is over ("Keep that batch" in the other window): the list goes with it.
  otherWindow(ui, []);
  assert.equal(replace.hidden, true);
  assert.equal(replace.querySelector('.rv-againbox').hidden, true);
  assert.deepEqual(linesOf(replace), []);
});

// --- the numbers of the lists ----------------------------------------------------------------------------------
test('the numbers are read again when the viewer moves to a list, and when a list of batches names one this window did not know; not for a card, a page turn or the passing of time, and only by reading', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  for (let n = 0; n < 60; n += 1) world.sessions.push(like(first, { id: `20261109T0000${String(n).padStart(2, '0')}Z-${String(n).padStart(8, 'a')}`, state: 'applied', canPrepareAgain: false, canAbandon: false, notes: [] }));
  const ui = await opened(t, { project: EDIT, world });
  const count = () => gets(ui, '/api/review/summary').length;
  const lists = () => gets(ui, '/api/review/sessions').filter((call) => call.path === '/api/review/sessions').length; // the list of batches, not a card
  // `extra`: summaries read; `batches`: lists of batches read (the list is read with a move that shows it)
  const moved = async (how, by, extra, batches = 0) => {
    const before = [count(), lists()];
    await by();
    await ui.server.flush();
    assert.deepEqual([count() - before[0], lists() - before[1]], [extra, batches], how);
  };
  assert.equal(count(), 1, 'one summary for the first reading');
  await moved('a lane is picked', () => ui.root.querySelectorAll('button.rv-lane').find((button) => button.dataset.lane === 'L3-L1-depends_on').click(), 1);
  await moved('the entry "In batches"', () => entriesOf(ui).batched.click(), 1, 1);
  await moved('a card is opened from the list', () => lineOf(ui, first.id).click(), 0);
  await moved('Back to the list', () => ui.screen.openRoute(['view', 'batched']), 1, 1);
  await moved('Forward to the card', () => ui.screen.openRoute(['batch', first.id]), 0);
  await moved('Back again', () => ui.screen.openRoute(['view', 'batched']), 1, 1);
  await moved('the address that is shown, once more', () => ui.screen.openRoute(['view', 'batched']), 0);
  await moved('the next page of the batches', () => ui.root.querySelectorAll('.rv-sesspager button')[1].click(), 0, 1);
  await moved('and the page before it', () => ui.root.querySelectorAll('.rv-sesspager button')[0].click(), 0, 1);
  // Another window prepared a batch meanwhile: the viewer leaves the list and comes back, and it is there.
  const meanwhile = prepareIn(world, { decisions: [{ edgeId: 'e_b2', decision: 'reject', revision: 1 }] });
  await moved('the queue', () => entriesOf(ui).queue.click(), 1);
  assert.equal(lineOf(ui, meanwhile.id), undefined);
  await moved('and "In batches" again', () => entriesOf(ui).batched.click(), 1, 1);
  assert.equal(lineOf(ui, meanwhile.id).dataset.session, meanwhile.id, 'the list of batches is read with the move, as the numbers are');
  await moved('time passes', async () => { ui.timers.run(); await settled(); ui.timers.run(); }, 0);
  assert.deepEqual(ui.timers.waiting, [], 'nothing is left on a timer');
  // "Model changed": everything is read again; the list of batches fails and is asked for again by its
  // button. Meanwhile another window prepared a batch: the list names one this window did not know.
  ui.screen.show(true);
  await settled();
  for (let round = 0; round < 10 && !ui.server.waiting('/api/review/sessions').length; round += 1) {
    for (const call of ui.server.waiting()) await ui.server.answer(call);
    await settled();
  }
  await ui.server.fail(ui.server.waiting('/api/review/sessions')[0], 'NETWORK');
  await ui.server.flush();
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  assert.equal(countOf(ui, 'batched'), '2');
  await moved('the list of batches names a batch this window did not know', () => ui.root.querySelector('.rv-sessions button.rv-retry').click(), 1, 1);
  assert.equal(lineOf(ui, second.id).dataset.session, second.id);
  assert.equal(countOf(ui, 'batched'), '3', 'the entries are drawn from it');
  assert.equal(ui.tab.textContent.includes(String(world.queue.length)), true, 'and so is the number on the tab');
  assert.deepEqual(ui.server.posts(), [], 'reading the numbers never writes');
  assert.ok(ui.server.calls.every((call) => call.method === 'GET'));
});

// --- the tray in a view without a row to decide ------------------------------------------------------------------
test('where no row can be decided the tray folds to its counts and buttons, with a button that unfolds it; it is open while a refusal stands or a row can be decided', async (t) => {
  const world = model();
  const mine = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm'], ['e_b2', 'reject'], ['e_c3', 'defer'])) });
  const tray = ui.root.querySelector('.rv-tray');
  const { unfold, prepare } = trayOf(ui);
  const state = () => [tray.classList.contains('foldable'), tray.classList.contains('folded'), unfold.hidden, unfold.getAttribute('aria-expanded')];
  assert.deepEqual(state(), [false, false, true, 'false'], 'the queue: its rows are decided here, the tray is whole');
  await entriesOf(ui).batched.click();
  await ui.server.flush();
  assert.deepEqual(state(), [true, true, false, 'false'], '"In batches": the notes fold away, the counts and the buttons stay');
  assert.equal(unfold.textContent, S.review.trayNotes(1));
  assert.ok(ui.root.querySelector('.rv-trayrow').contains(unfold) && ui.root.querySelector('.rv-trayrow').contains(prepare));
  for (const strings of [S, KO]) assert.ok(strings.review.trayNotes(3).includes('3'));
  unfold.focus();
  await unfold.click();
  assert.deepEqual(state(), [true, false, false, 'true']);
  assert.ok(focusOn(unfold));
  await unfold.click();
  assert.deepEqual(state(), [true, true, false, 'false']);
  // A card has no row to decide either.
  await lineOf(ui, mine.id).click();
  await ui.server.flush();
  assert.deepEqual(state(), [true, true, false, 'false']);
  // A refusal: the tray is open, whatever the view.
  const pressed = press(ui, prepare);
  await settled();
  await ui.server.refuse(ui.server.posts()[0], { code: 'GUI_BUSY', message: 'the GUI is preparing another change' }, 423);
  await pressed;
  await ui.server.flush();
  assert.deepEqual(state(), [false, false, true, 'false'], 'what was refused is not folded away');
  assert.equal(trayOf(ui).refused.hidden, false);
  // [Prepare again]: its rows in "In batches" can be decided, so the tray is whole there.
  ui.screen.refused = null;
  await cardOn(ui).querySelector('button.rv-again').click();
  await trayOf(ui).replace.querySelector('button.rv-replacerows').click();
  await ui.server.flush();
  assert.deepEqual(state(), [false, false, true, 'false']);
  await entriesOf(ui).queue.click();
  await ui.server.flush();
  assert.deepEqual(state(), [false, false, true, 'false']);
});

// --- small things ---------------------------------------------------------------------------------------------
test('Esc on the [Abandon] question answers it as [Keep] does: nothing is sent and the keyboard is back on [Abandon]; while the request is on its way Esc does nothing', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const ui = await opened(t, { project: EDIT, world, hash: `#review/batch/${batch.id}` });
  ui.screen.openRoute(['batch', batch.id]);
  await ui.server.flush();
  const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
  const actions = () => cardOn(ui).querySelector('.rv-cardactions');
  let event = await actions().fire('keydown', { key: 'Escape', target: button('abandon') });
  assert.equal(event.defaultPrevented, false, 'no question is open: the key is not the card\'s');
  await button('abandon').click();
  assert.ok(focusOn(button('abandonno')));
  event = await actions().fire('keydown', { key: 'Escape', target: button('abandonno') });
  assert.equal(event.defaultPrevented, true);
  assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null, 'the question is closed');
  assert.ok(focusOn(button('abandon')), 'and the keyboard is where it was asked from');
  assert.deepEqual(ui.server.posts(), []);
  await button('abandon').click();
  const pressed = press(ui, button('abandonyes'));
  await settled();
  event = await actions().fire('keydown', { key: 'Escape', target: button('abandonyes') });
  assert.notEqual(cardOn(ui).querySelector('.rv-abandonask'), null, 'the request is on its way: the question stands');
  await ui.server.flush();
  await pressed;
  assert.equal(batch.state, 'abandoned');
});

test('the words say what happens: what [Abandon] frees, what a conflict needs next, what [Save defers] needs with --read-only, and where the work folder went', async (t) => {
  for (const strings of [S, KO]) {
    const B = strings.review.batch;
    // A suggested Edge returns to the queue, a reopened one stays rejected: counted apart, and only what there is.
    for (const words of [B.abandonAsk, B.next.abandoned]) {
      assert.ok(words(2, 1).includes('2') && words(2, 1).includes('1'));
      assert.notEqual(words(2, 1), words(2, 0));
      assert.notEqual(words(0, 1), words(1, 0), 'a batch of reopens only does not say that anything returns to the queue');
      assert.ok(words(2, 1).startsWith(words(2, 0).slice(0, -1)) && words(2, 1).endsWith(words(0, 1).slice(words(0, 1).indexOf(':') + 2)), 'the two parts are the sentences of each alone');
    }
    assert.notEqual(B.conflict(true), B.conflict(false));
  }
  assert.match(S.review.batch.abandonAsk(2, 1), /2 suggested Edges return to the queue, 1 reopened Edge stays rejected/);
  assert.match(S.review.batch.next.abandoned(1, 2), /1 suggested Edge is back in the queue, 2 reopened Edges stay rejected/);
  assert.match(S.review.batch.conflict(true), /and approve the new batch\.$/);
  assert.match(S.review.batch.conflict(false), /and apply the new batch\.$/);
  // With --read-only [Save defers] says how to get it, and that the defers stay.
  const ui = await opened(t, { project: { ...PROJECT, edit: false }, storage: memory(draftOf(['e_a1', 'defer'], ['e_b2', 'confirm'])) });
  const { save, defersWhy, prepare, why } = trayOf(ui);
  assert.deepEqual([save.disabled, defersWhy.textContent], [true, S.review.defersWhy.editOff]);
  assert.match(S.review.defersWhy.editOff, /--read-only.*inspan gui.*--read-only/);
  assert.match(S.review.defersWhy.editOff, /stay in the draft/);
  assert.notEqual(S.review.defersWhy.editOff, why.textContent, 'not the sentence of [Prepare batch]');
  assert.equal(prepare.disabled, true);
  await ui.screen.sendDefers();
  await ui.screen.prepareBatch();
  assert.deepEqual(ui.server.posts(), [], 'and nothing is sent');
});

test('a cycle that a waiting confirmation of another batch closes: the row and the tray name that batch with its state, as a link, and say what to do', async (t) => {
  const world = model();
  const theirs = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_a1', 'confirm'])) });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  await ui.server.refuse(ui.server.posts()[0], like(errorSample('decisions that cannot be prepared').body.error, { blocked: [{ edgeId: 'e_a1', reason: 'cycle',
    cycle: { nodeIds: ['n_reqb', 'n_hub1', 'n_reqb'], nodeKeys: ['PRD-002', 'BIZ-001', 'PRD-002'], edgeIds: ['e_a1', 'e_d4'], waiting: [{ edgeId: 'e_d4', sessionId: theirs.id, sessionState: 'open' }] } }] }));
  await pressed;
  await ui.server.flush();
  const W = F.reason;
  const words = `${W.cycle} PRD-002 → BIZ-001 → PRD-002 · ${F.cycleEdges} e_d4 · e_d4 ${W.waiting(S.review.batch.states.open)} ${theirs.id}. ${W.waitingDo}`;
  assert.equal(ui.row('e_a1').querySelector('.rv-rowblocked').textContent, `${F.row} ${words}`);
  const [line] = linesOf(trayOf(ui).refused);
  assert.ok(line.textContent.includes(words));
  assert.match(W.waitingDo, /Abandon that batch or prepare it again/);
  const way = line.querySelector('.rv-waiting');
  assert.deepEqual([way.dataset.edge, way.dataset.session], ['e_d4', theirs.id]);
  await way.querySelector('button.rv-batchlink').click();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, theirs.id, 'the batch that holds the waiting confirmation opens from the words');
});

test('a list read again after another window\'s change stays where the viewer scrolled it, with its row selected; another page starts at its top', async (t) => {
  const world = model();
  world.queue = [...Array.from({ length: 60 }, (_, index) => edgeRow(`e_${String(index).padStart(3, '0')}`, REQ_A, HUB1, { hubRows: 60 })), ...world.queue.slice(3)];
  world.lanes[0] = lane('L2', 'L1', 'depends_on', 60);
  const ui = await opened(t, { project: EDIT, world, storage: shared() });
  const list = ui.root.querySelector('.rv-list');
  await ui.toggle('e_005', 'confirm').click();
  await openOf(ui, 'e_030').click();
  await ui.server.flush();
  list.scrollTop = 700;
  const lists = gets(ui, '/api/find').length;
  otherWindow(ui, []); // the other window prepared the decision: the work folder changed, the list is read again
  await ui.server.flush();
  assert.equal(gets(ui, '/api/find').length, lists + 1, 'the same list was read again');
  assert.equal(ui.screen.selected, 'e_030', 'the row stays selected');
  assert.equal(list.scrollTop, 700, 'and the list stays where it was scrolled');
  await ui.root.querySelector('.rv-pager').querySelectorAll('button')[1].click();
  await ui.server.flush();
  assert.equal(list.scrollTop, 0, 'the next page starts at its top');
});
