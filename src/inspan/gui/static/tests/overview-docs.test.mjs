import assert from 'node:assert/strict';
import test from 'node:test';

import { readFileSync } from 'node:fs';

import { bulkLoader } from '../bulk.mjs';
import { IMPLEMENTATION_ITEMS, OverviewScreen, bulkAttention, bulkView, byKeyboard, focusCard, splitAttention } from '../overview.mjs';
import * as en from '../strings.en.mjs';
import { installDom, installFetch } from './fake-dom.mjs';

const states = (over) => ({ pending: 0, batched: 0, reflected: 0, reference: 0, excluded: 0, deferred: 0, ...over });
// A GET /api/bulk result: the ledger's status, and the first rows and totals of the lists documents and questions.
const ledgerResult = () => ({
  progress: { total: 6, pending: 3, batched: 0, reflected: 2, reference: 1, excluded: 0, deferred: 0 }, projectMismatch: false,
  documents: { kind: 'documents', total: 2, head: { unavailable: null }, rows: [] },
  questions: { kind: 'questions', total: 1, head: { unavailable: null }, rows: [] },
  indexedDocuments: 3, blockingQuestions: 1, batchCount: 1,
});

test('bulkView carries the lists and their totals; without a ledger, how to start with one', () => {
  const result = ledgerResult();
  const v = bulkView({ result });
  assert.equal(v.documents, result.documents);
  assert.equal(v.questions, result.questions);
  assert.equal(v.done, 33);
  const unavailable = { state: 'no_ledger', cli: 'inspan gui --ledger <ledger> --index <index> --project /p', error: null };
  assert.deepEqual(bulkView({ result: null, gui: { unavailable } }), { unavailable });
  assert.equal(bulkView({ result: null, gui: {} }), null, 'an answer without the words draws nothing');
  assert.equal(bulkView(null), null);
  assert.deepEqual(bulkView({ error: { code: 'X' } }), { error: { code: 'X' } });
});

test('implementation items fold away only while no code file is registered', () => {
  const items = [{ key: 'errors' }, { key: 'noTests' }, { key: 'pendingSections' }, { key: 'noCode' }, { key: 'isolated' }];
  assert.deepEqual(splitAttention(items, false), { lead: items, folded: [] });
  const split = splitAttention(items, true);
  assert.deepEqual(split.lead.map((i) => i.key), ['errors', 'pendingSections', 'isolated']);
  assert.deepEqual(split.folded.map((i) => i.key), ['noTests', 'noCode']);
  for (const key of ['badRuns', 'noTests', 'noRun', 'noCode', 'drift', 'missingUnits']) assert.ok(IMPLEMENTATION_ITEMS.has(key));
  assert.ok(!IMPLEMENTATION_ITEMS.has('pendingSections'));
});

test('a failed /api/bulk counts as nothing pending and no questions: the attention list still draws', () => {
  // bulkView({error}) has no `questions`; reading v.questions.total there left the whole screen on its spinner.
  const failed = bulkView({ error: { code: 'INVALID_INPUT', message: 'input file not found: ledger.json' } });
  assert.deepEqual(bulkAttention(failed), { pending: 0, questions: { total: 0, blocking: 0 } });
  assert.deepEqual(bulkAttention(null), { pending: 0, questions: { total: 0, blocking: 0 } }, 'no ledger served');
  const result = ledgerResult();
  assert.deepEqual(bulkAttention(bulkView({ result })), { pending: 3, questions: { total: 1, blocking: 1 } });
  const unread = { ...result.questions, total: null, head: { unavailable: { state: 'ledger_unreadable', cli: null, error: { code: 'X', message: 'x' } } } };
  assert.deepEqual(bulkAttention(bulkView({ result: { ...result, questions: unread } })), { pending: 3, questions: { total: 0, blocking: 0 } },
    'a list the server could not make counts nothing');
  assert.deepEqual(bulkAttention(bulkView({ result: null, gui: { unavailable: { state: 'no_ledger', cli: 'x' } } })), { pending: 0, questions: { total: 0, blocking: 0 } });
});

// The overview's data with nothing wrong in the model itself (GET /api/overview result).
const quietModel = () => ({
  implementation: { nodes: [], observations: { counts: {} }, drift: { status: 'ok' }, units: { status: 'not_checked' }, artifacts: { files: 3 } },
  traces: { features: [], total: 0, gapped: 0 }, quality: { status: 'reported' }, broken: null, validation: { errors: [], foldedWarnings: 0 },
  checks: { cycles: [], validationErrors: 0 }, relations: { totals: { suggested: 0 } }, contentSchemas: { withoutSchema: 0 },
  items: { badRuns: 0, noTests: 0, noRun: 0, runsUnchecked: 0, noCode: 0, isolated: 0, withoutSchema: 0, quality: 0, findings: 0 },
});

test('the "needs attention" list is drawn when /api/bulk failed, and counts the ledger when it answered', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const screen = Object.create(OverviewScreen.prototype);
  const revealed = [];
  Object.assign(screen, { runsChecked: true, openBroken: null, openList() {}, revealCard: (name) => revealed.push(name) });
  const lines = (el) => el.querySelectorAll('li').map((li) => [li.className, li.querySelector('b').textContent, li.querySelector('span').textContent]);

  // A wrong or rewritten ledger: bulkView() has only the error. The list used to throw here and leave the screen on its spinner.
  const failed = bulkView({ error: { code: 'INVALID_INPUT', message: 'input file not found: ledger.json' } });
  const clear = screen.attention(quietModel(), failed);
  assert.deepEqual([clear.className, clear.textContent], ['allclear', en.S.ov.allClear]);
  const model = quietModel();
  Object.assign(model, { validation: { errors: ['one', 'two'], foldedWarnings: 0 }, checks: { cycles: [], validationErrors: 2 } });
  assert.deepEqual(lines(screen.attention(model, failed)), [['err', '2', en.S.ov.att.errors(2)]], 'the model\'s own items are still listed');
  assert.deepEqual(lines(screen.attention(model, null)), [['err', '2', en.S.ov.att.errors(2)]], 'no ledger served');

  // The model checks hold the ledger's pending sections; the recorded questions are the questions-and-assumptions
  // card's, and suggested Edges and files to observe are open items (open-items.mjs): none of them is a line here.
  const busy = quietModel();
  Object.assign(busy, { relations: { totals: { suggested: 4 } } });
  busy.implementation.observations.counts = { changed: 2, missing: 1 };
  const list = screen.attention(busy, bulkView({ result: ledgerResult() }));
  assert.deepEqual(lines(list), [['warn', '3', en.S.ov.att.pendingSections(3)]]);
  assert.equal(list.querySelectorAll('button').length, 0);
  assert.deepEqual(revealed, []);
  for (const key of ['recordedQuestions', 'suggested', 'changedFiles']) assert.equal(en.S.ov.att[key], undefined, key);
});

// A card as dom.mjs card() draws it: a heading and a body.
function fakeCard(dom, extra = []) {
  const card = dom.el('section');
  const head = dom.el('h4');
  card.append(head, ...extra);
  return { card, head };
}

test('the Node drawer takes the keyboard when it is opened from the keyboard, and Esc gives it back', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  assert.deepEqual([byKeyboard({ detail: 0 }), byKeyboard({ detail: 1 }), byKeyboard({ detail: 2 }), byKeyboard(undefined)], [true, false, false, false],
    'Enter or Space on a button is a click without a pointer press');
  const drawerRoot = dom.el('aside');
  drawerRoot.hidden = true;
  const opener = dom.el('button');
  const shown = [];
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { selected: null, opener: null, traceBox: null, data: null, onOpened() {},
    drawer: { root: drawerRoot, splitter: null },
    detail: { nodeId: null, show(id) { shown.push(id); this.nodeId = id; return Promise.resolve(); }, empty() { this.nodeId = null; } } });
  // A pointer click: the drawer opens, the focus stays where the pointer left it.
  opener.focus();
  screen.select('n1', { opener, push: false, focus: byKeyboard({ detail: 1 }) });
  assert.deepEqual([drawerRoot.hidden, document.activeElement === opener, drawerRoot.getAttribute('tabindex')], [false, true, null]);
  screen.select(null, { push: false });
  // Enter on the same button: the drawer is 270 Tab stops away, so the keyboard is put on it.
  screen.select('n1', { opener, push: false, focus: byKeyboard({ detail: 0 }) });
  assert.deepEqual([drawerRoot.hidden, document.activeElement === drawerRoot, drawerRoot.getAttribute('tabindex')], [false, true, '-1']);
  // Esc (select(null)) closes it and the focus returns to the control that opened it.
  screen.select(null, { push: false });
  assert.deepEqual([drawerRoot.hidden, document.activeElement === opener, shown], [true, true, ['n1', 'n1']]);
  // Every control that opens the drawer says how it was pressed.
  const source = readFileSync(new URL('../overview.mjs', import.meta.url), 'utf8');
  const opens = source.match(/addEventListener\('click', .*this\.select\(.*opener: \w+.*\)\);/g);
  assert.equal(opens.length, 3);
  for (const line of opens) assert.match(line, /^addEventListener\('click', \(event\) => this\.select\(.*, focus: byKeyboard\(event\) \}\)\);$/, line);
});

test('"Show" for a card of the same screen moves the keyboard to that card', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const fold = dom.el('details');
  const { card, head } = fakeCard(dom, [fold]);
  card.dataset.card = 'questions';
  const root = dom.el('div');
  root.append(dom.el('section'), card);
  const screen = Object.create(OverviewScreen.prototype);
  screen.root = root;
  const button = dom.el('button');
  button.focus();
  screen.revealCard('questions');
  assert.deepEqual([card.scrolledTo, fold.open, head.getAttribute('tabindex'), document.activeElement === head], [1, true, '-1', true]);
  screen.revealCard('never-drawn');
  assert.equal(document.activeElement, head, 'a card that is not on the screen changes nothing');
  assert.equal(focusCard(null), false);
  assert.equal(focusCard(dom.el('section')), false, 'no heading: the focus is not moved');
});

test('a "Try again" that succeeds keeps the keyboard on the ledger card the redraw brings', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const answer = { result: { progress: {} }, gui: { snapshotHash: 'h-retry' } };
  const net = installFetch(() => answer);
  t.after(() => { net.remove(); bulkLoader.invalidate(); });
  const run = async (focusOf) => {
    bulkLoader.invalidate();
    const old = fakeCard(dom);
    const retry = dom.el('button');
    old.card.append(retry);
    const next = fakeCard(dom);
    const drawn = [];
    const screen = Object.create(OverviewScreen.prototype);
    Object.assign(screen, { root: { closest: () => null }, loaded: {}, hash: 'h-retry', harness: null, retrying: false, retryTimer: null,
      bulk: { error: { code: 'INVALID_INPUT', message: 'input file not found: ledger.json' } }, bulkBox: old.card, paintRecent() {},
      draw(bulk, options) { drawn.push([Boolean(bulk.error), options]); this.bulk = bulk; this.bulkBox = next.card; } });
    const focused = focusOf({ retry, old });
    if (focused) focused.focus(); else document.activeElement = document.body;
    await screen.retryBulk();
    assert.deepEqual(drawn, [[false, { refresh: false }]]);
    return { next, focused };
  };
  // Enter on the button of the error card: the card is drawn again without it.
  const pressed = await run(({ retry }) => retry);
  assert.deepEqual([document.activeElement === pressed.next.head, pressed.next.head.getAttribute('tabindex')], [true, '-1']);
  // The timed retry succeeds while the keyboard is somewhere else: it stays there.
  const other = dom.el('button');
  const timed = await run(() => other);
  assert.deepEqual([document.activeElement === other, timed.next.head.getAttribute('tabindex')], [true, null]);
});

test('a 200 answer that the ledger cannot be read keeps the error card and its retry, and the next answer brings the ledger back', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  let answer = { result: null, gui: { cli: 'inspan bulk status ledger.json --index index.json',
    unavailable: { state: 'ledger_unreadable', cli: null, error: { code: 'INVALID_LEDGER', message: 'ledger.json: not a ledger' } } } };
  const net = installFetch(() => answer);
  t.after(() => { net.remove(); bulkLoader.invalidate(); });
  bulkLoader.invalidate();
  const old = fakeCard(dom);
  const drawn = [];
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { root: { closest: () => null }, loaded: {}, hash: 'h-retry', harness: null, retrying: false, retryTimer: null,
    bulk: { error: { code: 'INVALID_INPUT', message: 'input file not found: ledger.json' } }, bulkBox: old.card, paintRecent() {},
    bulkCard: () => fakeCard(dom, [dom.el('button')]).card,
    draw(bulk) { drawn.push(bulk); this.bulk = bulk; } });
  t.after(() => clearTimeout(screen.retryTimer));
  await screen.retryBulk();
  assert.deepEqual(drawn, [], 'still unreadable: no redraw of the grid');
  assert.deepEqual([screen.bulk.error.code, screen.bulk.error.message], ['INVALID_LEDGER', 'ledger.json: not a ledger']);
  assert.notEqual(screen.bulkBox, old.card, 'the card shows the new reason');
  assert.ok(screen.retryTimer, 'the timed retry goes on');
  answer = { result: { progress: {} }, gui: { snapshotHash: 'h-retry' } };
  await screen.retryBulk();
  assert.equal(drawn.length, 1, 'the file is back: the ledger is drawn, nothing failed was kept');
  assert.equal(drawn[0], answer);
});
