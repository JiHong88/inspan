// The lenses of the Connections screen (focus.mjs), the reach ladder on its card, the Reach lenses, the
// lists of the reach and the workflows list (find.mjs), and the one rule that decides the lens a target
// opens with (wiring.mjs defaultLens). The server is the stand-in of lens-contract.json (lens-standin.mjs),
// which faults any request, argument or field that file does not name; the Node routes are the stand-in
// of focus-contract.json, the lists and Home that of home-contract.json.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { findAddress } from '../find.mjs';
import { BREAKS_MAX, DIRS, LENSES, LENS_CAPS, STEPS, STEP_MARKS, breakWords, focusAddress, newLadder, parseFocusRoute, reachEmpty, reachQuery } from '../focus.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { LENS_ENTRIES, defaultLens } from '../wiring.mjs';
import { flushFocus, settled } from './fake-dom.mjs';
import { WHOLE, entryOf, mount, partsOf } from './focus-standin.mjs';
import * as home from './home-standin.mjs';
import { CONTRACT, sample } from './lens-contract.mjs';
import { USUAL, ladderAnswer, reachOf } from './lens-standin.mjs';
import { CONTRACT as SOURCE } from './source-contract.mjs';

const { values } = CONTRACT;
const R = S.focus.reach;
const L = S.find.list;
const UX = WHOLE.result.target.id; // UX-011, a Node of the stand-in's model with groups on both sides
const API = 'n_api_order'; // API-001, the first row of UX-011's group L4 (down)
const TARGET = (({ id, key, title, layer, type, lifecycle }) => ({ id, key, title, layer, type, lifecycle }))(WHOLE.result.target);
const here = (name) => readFileSync(new URL(name, import.meta.url), 'utf8');
const texts = (els) => els.map((el) => el.textContent);
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
const total = (page) => page.findRoot.querySelector('.fl-total b').textContent;
const tabs = (root) => [...root.querySelectorAll('.fx-lenses [role=tab]')];
const onTab = (root) => tabs(root).find((tab) => tab.getAttribute('aria-selected') === 'true');
const keyDown = (el, name, fields = {}) => el.fire('keydown', { key: name, altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, ...fields });
// A reach wide enough for every rule of the drawing: three layers, a file bound to Nodes of two layers
// (so the files of all layers are fewer than the steps together), more breaks than a ladder carries.
const WIDE = { steps: { L4: [6, 3, 4], L5: [3, 2, 2], L6: [1, 0, 1] }, shared: 1, breaks: 12 };
// The number a control of a ladder stands for, by its name (data-at `<dir>/<layer|all>/<mark|all>`).
const numberOf = (ladder, at) => {
  const [, layer, mark] = at.split('/');
  if (mark === 'breaks') return ladder.breaks.total;
  const numbers = layer === 'all' ? ladder.total : ladder.steps.find((step) => step.layer === layer);
  return mark === 'all' ? numbers.nodes : numbers[mark];
};
const queryOf = (id, at) => {
  const [dir, layer, mark] = at.split('/');
  return reachQuery(id, dir, { layer: layer === 'all' ? null : layer, mark: mark === 'all' ? null : mark });
};

// --- the one rule of the lens ---------------------------------------------------------------------------

test('defaultLens: the entry decides, as lens-contract.json says; kind and layer are passed and change nothing', () => {
  const { lens } = values;
  assert.equal(lens.function, 'defaultLens');
  assert.equal(lens.module, 'wiring.mjs');
  assert.ok(here('../wiring.mjs').includes('export function defaultLens({ kind, layer, entry } = {})'), 'the function the contract names, where it names it');
  assert.deepEqual(LENS_ENTRIES, { ...lens.entries, ...SOURCE.values.lensEntries }, 'one table: the owner\'s decision of 2026-11-13, and the entries of stage P4 (source-contract.json)');
  assert.deepEqual(lens.entries, { walk: 'connections', link: 'connections', search: 'connections', workflows: 'down', rules: 'scope' });
  assert.deepEqual(LENSES, [...lens.lenses, 'source'], 'the Source lens comes after the lenses of stage P3');
  for (const [entry, wanted] of Object.entries(lens.entries)) {
    for (const kind of ['node', 'rule', 'file', null, undefined]) {
      for (const layer of [...values.layers, null, undefined]) assert.equal(defaultLens({ kind, layer, entry }), wanted, `${entry} ${kind} ${layer}`);
    }
  }
  // Any other entry, and none, gives Connections: no name of an object's own properties counts as an entry.
  for (const entry of [undefined, null, '', 'Walk', 'down', 'scope', 'connections', 'toString', 'constructor', '__proto__', 'hasOwnProperty']) {
    assert.equal(defaultLens({ kind: 'node', layer: 'L1', entry }), 'connections', String(entry));
  }
  assert.equal(defaultLens(), 'connections');
});

test('every way a target is opened asks defaultLens with its entry: a start, a walk, a step back, a Node opened last, a break; the address carries the lens it gave', async (t) => {
  const page = mount(t);
  const last = () => page.calls.lenses[page.calls.lenses.length - 1];
  // A start (app.mjs selectNode: search picks, list rows, other tabs and links), with each entry.
  for (const [entry, lens] of Object.entries(values.lens.entries)) {
    page.screen.start({ id: UX }, { entry });
    await settled();
    assert.deepEqual(last(), { kind: 'node', layer: null, entry }, entry);
    assert.equal(page.nav.read(), focusAddress(UX, lens), `${entry} opens ${lens}`);
  }
  // `rules` led to the rule's address: the Node at the Rule scope lens, its scope asked once the Node is drawn.
  assert.equal(page.nav.read(), `#focus/rule/${UX}`);
  assert.deepEqual([page.screen.state, page.screen.lens], ['shown', 'scope']);
  assert.ok(page.srv.paths().includes(`/api/focus/rule/${UX}`));
  // The entry `workflows` drew the Reach down lens.
  page.screen.start({ id: UX }, { entry: 'workflows' });
  await settled();
  assert.equal(onTab(page.root).dataset.at, 'down');
  assert.ok(page.root.querySelector('.fx-reach[data-dir=down]'));
  // A walk from a row, then a step of the path back from a Reach lens: Connections both times.
  page.screen.start({ id: UX }, { entry: 'link' });
  await settled();
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.deepEqual(last(), { kind: 'node', layer: 'L4', entry: 'walk' }, 'a press on a row is a walk');
  assert.equal(page.nav.read(), focusAddress(API));
  await page.press(page.act('lens').find((tab) => tab.dataset.at === 'down'));
  assert.equal(page.nav.read(), focusAddress(API, 'down'));
  const asked = page.calls.lenses.length;
  await page.press(page.act('step', page.bar)[0]);
  assert.equal(page.calls.lenses.length, asked + 1);
  assert.deepEqual(last(), { kind: 'node', layer: 'L3', entry: 'walk' }, 'a step back is a walk');
  assert.equal(page.nav.read(), focusAddress(UX), 'a walk gives Connections, also from a Reach lens');
  // A break of a Reach lens opens its Node as a new path, as a row of a list does.
  await page.open(focusAddress(UX, 'down'));
  const brk = page.act('brk')[0];
  await page.press(brk);
  assert.equal(last().entry, 'link');
  assert.equal(page.screen.trail.length, 1, 'a new path');
  assert.equal(page.nav.read(), focusAddress(page.screen.target));
  // A Node opened last, from the tab's start.
  await page.open('#focus');
  await page.press(page.act('recent')[0]);
  assert.equal(last().entry, 'link');
  assert.equal(page.nav.read(), focusAddress(page.calls.recent[0].id));
  // Nothing in the screen sets a lens but the address and this rule.
  const source = here('../focus.mjs');
  const goes = source.match(/this\.go\([^;]*;/g);
  assert.ok(goes.length >= 3);
  for (const call of goes) assert.ok(/lens: (this\.lensOf\(|route\.lens)/.test(call), call);
  assert.deepEqual(source.match(/this\.lens = [^;]+;/g), ["this.lens = 'connections';", 'this.lens = route.lens;', 'this.lens = lens;', 'this.lens = lens;', "this.lens = 'connections';", "this.lens = 'connections';",
    "this.lens = 'connections';"], 'the start, an address, go(), a lens pressed, the tab\'s start, an address it cannot show and a file\'s screen (no Node, no lens)');
  assert.equal(source.split('this.defaultLens(').length, 2, 'one place asks the rule: lensOf');
  const moves = source.match(/this\.move\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)/g);
  assert.equal(moves.length, 7, 'a walk, a step back, a Node of a file\'s screen, a Node of a document, an input batch or a ChangeSet, a Node opened last, a break, and the id of no file opened as a Node');
  for (const call of moves) assert.ok(/, ('(walk|link)'|entry)(, \{ tab: ('code', file: [^{}]+|entry === 'change' \? 'history' : 'source') \})?\)$/.test(call), call);
  page.done();
});

test('the openers outside the screen name their entry: a search pick `search`, a row of a list `link`, a row of the workflows list `workflows`, a row of the rules list `rules`, and the page passes it on', async () => {
  const app = here('../app.mjs');
  const find = here('../find.mjs');
  const wiring = here('../wiring.mjs');
  assert.equal(app.split('focus.start(').length, 2, 'app.mjs opens a Node on the screen in one place');
  assert.ok(app.includes('focus.start({ id: nodeId }, { write, entry });'));
  assert.ok(app.includes("function openListNode(nodeId, entry = 'link') {\n  const shown = selectNode(nodeId, { entry });"));
  assert.ok(app.includes('    defaultLens, // the lens a Node opens with'), 'the screen gets the page\'s rule');
  assert.ok(wiring.includes("await page.select(node.id, { tab, entry: 'search' });"), 'the search answer cannot tell a rule: its pick is `search`');
  assert.equal(find.split('this.openNode(').length, 2, 'the lists open a Node in one place');
  assert.ok(find.includes("onclick: () => this.node(row.id, ENTRY[kind] || 'link') }"));
  assert.ok(find.includes("const ENTRY = { rules: 'rules', workflows: 'workflows' };"));
  // The search pick itself: the entry it names, whatever the Node is.
  const { openSearchPick } = await import('../wiring.mjs');
  const picked = [];
  await openSearchPick({ id: 'n_rule_api' }, undefined, { state: { selected: null }, select: (id, how) => { picked.push([id, how]); }, pane: () => null, searching: () => false });
  assert.deepEqual(picked, [['n_rule_api', { tab: undefined, entry: 'search' }]]);
});

// --- the lenses and their addresses ---------------------------------------------------------------------

test('the address names the lens: written and read back for each lens, and the contract\'s addresses', () => {
  const id = 'n_ux_outbound';
  assert.equal(focusAddress(id), values.addresses.node.replace('{id}', id));
  for (const dir of DIRS) assert.equal(focusAddress(id, dir), values.addresses.reach.replace('{id}', id).replace('{dir}', dir));
  assert.equal(focusAddress(id, 'scope'), values.addresses.rule.replace('{id}', id));
  for (const lens of ['connections', ...DIRS]) assert.deepEqual(parseFocusRoute(partsOf(focusAddress(id, lens))), { kind: 'node', id, lens });
  assert.deepEqual(parseFocusRoute(partsOf(focusAddress(id, 'scope'))), { kind: 'node', id, lens: 'scope' }, 'a rule\'s address is the Node at the Rule scope lens');
});

test('a lens pressed adds one history entry with the same path; Back and Forward return to each lens and ask nothing; a reload opens the lens of the address', async (t) => {
  const page = mount(t);
  await page.open(focusAddress(UX));
  assert.deepEqual(texts(tabs(page.root)), [S.focus.lens.name.connections, S.focus.lens.name.down, S.focus.lens.name.up, S.focus.lens.name.source],
    'no Rule scope for a Node that declares none; the Source lens for every Node');
  const asked = () => [page.srv.asked.length, page.srv.reaches.length];
  const before = asked();
  await page.press(page.act('lens').find((tab) => tab.dataset.at === 'down'));
  assert.deepEqual(page.nav.hashes(), ['', focusAddress(UX), focusAddress(UX, 'down')], 'a lens is pushed, as the tab buttons of the page push');
  assert.deepEqual(page.nav.state(), { focus: { trail: page.screen.trail } }, 'with the path');
  assert.equal(page.live(), S.focus.lens.shown(S.focus.lens.name.down, page.screen.stepName(page.screen.trail[0])));
  same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the heading, as after any move of the screen');
  await page.press(page.act('lens').find((tab) => tab.dataset.at === 'up'));
  assert.ok(page.root.querySelector('.fx-reach[data-dir=up]'));
  assert.deepEqual(asked(), before, 'a lens asks nothing: the answers of the Node and its ladders are here');
  // The same lens pressed again adds nothing.
  await page.press(onTab(page.root));
  assert.equal(page.nav.entries.length, 4);
  await page.back();
  assert.equal(onTab(page.root).dataset.at, 'down');
  assert.ok(page.root.querySelector('.fx-reach[data-dir=down]'));
  await page.back();
  assert.equal(onTab(page.root).dataset.at, 'connections');
  assert.ok(page.root.querySelector('.fx-ladder'));
  await page.back(2);
  assert.equal(onTab(page.root).dataset.at, 'up');
  assert.deepEqual(asked(), before, 'Back and Forward ask nothing either');
  page.done();
  // A reload, or a link, at each lens address: that lens, read from the start.
  for (const lens of ['connections', ...DIRS]) {
    const fresh = mount(t, { hash: focusAddress(UX, lens) });
    await fresh.open();
    assert.equal(onTab(fresh.root).dataset.at, lens);
    assert.equal(fresh.nav.read(), focusAddress(UX, lens), 'the address stays');
    assert.equal(Boolean(fresh.root.querySelector('.fx-reach')), lens !== 'connections');
    assert.deepEqual(fresh.srv.order, [`/api/focus/node/${UX}`, ...DIRS.map((dir) => `/api/focus/node/${UX}/reach?dir=${dir}`), `/api/focus/node/${UX}/source`,
      `/api/find?kind=changes&node=${UX}&limit=1`]);
    fresh.done();
  }
});

test('the lens bar by keyboard: one stop for Tab (the lens shown), the arrows, Home and End move along it without opening, Enter opens', async (t) => {
  const page = mount(t);
  await page.open(focusAddress(UX));
  const bar = page.root.querySelector('.fx-lenses');
  assert.equal(bar.getAttribute('role'), 'tablist');
  assert.equal(bar.getAttribute('aria-label'), S.focus.lens.label);
  const stops = () => tabs(page.root).map((tab) => tab.getAttribute('tabindex'));
  assert.deepEqual(stops(), ['0', '-1', '-1', '-1'], 'Tab reaches the bar once, at the lens shown');
  const panel = page.root.querySelector('#fx-lens-panel');
  assert.equal(panel.getAttribute('role'), 'tabpanel');
  assert.equal(panel.getAttribute('aria-labelledby'), 'fx-lens-connections');
  assert.equal(onTab(page.root).getAttribute('aria-controls'), 'fx-lens-panel');
  const [first, second] = tabs(page.root);
  const third = tabs(page.root).at(-1); // the last lens of the bar
  first.focus();
  const event = await keyDown(first, 'ArrowRight');
  assert.ok(event.defaultPrevented);
  same(page.dom.document.activeElement, second);
  assert.deepEqual(stops(), ['-1', '0', '-1', '-1']);
  assert.equal(page.nav.read(), focusAddress(UX), 'moving opens nothing');
  await keyDown(second, 'End');
  same(page.dom.document.activeElement, third);
  await keyDown(third, 'ArrowRight');
  same(page.dom.document.activeElement, third, 'the row ends there');
  await keyDown(third, 'Home');
  same(page.dom.document.activeElement, first);
  await keyDown(first, 'ArrowLeft');
  same(page.dom.document.activeElement, first);
  const alt = await keyDown(first, 'ArrowRight', { altKey: true });
  assert.ok(!alt.defaultPrevented, 'Alt+→ is the browser\'s');
  same(page.dom.document.activeElement, first);
  await keyDown(first, 'ArrowRight');
  await page.press(page.dom.document.activeElement); // Enter or Space on a button is its click
  assert.equal(page.nav.read(), focusAddress(UX, 'down'));
  assert.deepEqual(page.nav.entries.length, 3, 'one entry for the lens opened, none for the one passed');
  same(page.dom.document.activeElement, page.title());
  assert.deepEqual(stops(), ['-1', '0', '-1', '-1']);
  page.done();
});

test('Rule scope is offered only when a ladder says the Node declares a rule\'s scope, and leads to the rule\'s address', async (t) => {
  const page = mount(t);
  const rule = sample('ladder', 'a Node that reaches nothing');
  assert.equal(rule.result.rule, true);
  for (const dir of DIRS) page.srv.ladders.fix({ ...rule, result: { ...rule.result, target: { ...rule.result.target, ...TARGET }, dir } });
  page.srv.holdReach();
  await page.open(focusAddress(UX));
  assert.deepEqual(tabs(page.root).map((tab) => tab.dataset.at), ['connections', 'down', 'up', 'source'], 'not before a ladder says so');
  await page.srv.freeReach();
  assert.deepEqual(tabs(page.root).map((tab) => tab.dataset.at), LENSES);
  assert.equal(tabs(page.root)[3].textContent, S.focus.lens.name.scope);
  await page.press(tabs(page.root)[3]);
  assert.deepEqual(page.nav.hashes(), ['', focusAddress(UX), `#focus/rule/${UX}`]);
  assert.deepEqual([page.screen.state, page.screen.lens, onTab(page.root).dataset.at], ['shown', 'scope', 'scope'], 'the Rule scope lens of the Node');
  await page.back();
  assert.equal(onTab(page.root).dataset.at, 'connections');
  page.done();
});

// --- the ladder on the card ------------------------------------------------------------------------------

test('the ladder is asked only after the Node\'s answer is drawn, and never for a Node that was left', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(focusAddress(UX));
  assert.deepEqual(page.srv.reaches, [], 'nothing of the reach before the Node');
  assert.equal(page.root.querySelector('.fx-ladder'), null);
  // The viewer goes on to another Node before the answer comes: the first is never asked.
  await page.open(focusAddress(API));
  await page.srv.release(0);
  assert.deepEqual(page.srv.reaches, []);
  page.srv.holdReach();
  await page.srv.free();
  assert.deepEqual(page.srv.order, [`/api/focus/node/${UX}`, `/api/focus/node/${API}`, `/api/focus/node/${API}/reach?dir=down`, `/api/focus/node/${API}/reach?dir=up`,
    `/api/focus/node/${API}/source`, `/api/find?kind=changes&node=${API}&limit=1`]);
  // Each part holds its place on the card while it is read.
  assert.equal(page.title().textContent, '출고 지시 API', 'the Node is drawn');
  assert.deepEqual(page.all('.fx-lpart').map((part) => [part.dataset.dir, part.dataset.state, part.querySelector('.fx-lnote').textContent]), [['down', 'reading', R.reading], ['up', 'reading', R.reading]]);
  await page.srv.freeReach();
  assert.deepEqual(page.all('.fx-lpart').map((part) => part.dataset.state), ['shown', 'shown']);
  page.done();
});

test('a late answer of a ladder does nothing: of a Node walked away from, or of the reading before "model changed"', async (t) => {
  const page = mount(t);
  page.srv.ladders.set(TARGET, 'down', WIDE);
  page.srv.holdReach();
  await page.open(focusAddress(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.screen.target, API);
  assert.equal(page.srv.reachWaiting.length, 4);
  const told = [page.calls.snapshots.length, page.calls.failures.length];
  page.srv.errors.set(`${UX}/reach/up`, { code: 'INTERNAL', status: 500 });
  await page.srv.releaseReach(0); // UX-011's ladders come now: one answer, one failure
  await page.srv.releaseReach(0);
  assert.deepEqual(page.all('.fx-lpart').map((part) => part.dataset.state), ['reading', 'reading'], 'they are not API-001\'s');
  assert.equal(page.root.querySelectorAll('.fx-lnum').length, 0);
  assert.deepEqual([page.calls.snapshots.length, page.calls.failures.length], told, 'a dropped answer names no snapshot, a dropped failure reports nothing');
  page.srv.errors.delete(`${UX}/reach/up`);
  await page.srv.freeReach();
  assert.equal(page.act('lnum').find((el) => el.dataset.at === 'down/L4/files').textContent, String(USUAL.down.steps.L4[2]), 'API-001\'s own numbers');
  // The model is read again: the ladder on its way is dropped and asked anew with the Node.
  page.srv.holdReach();
  page.screen.reload();
  await settled();
  const waiting = page.srv.reachWaiting.length;
  page.screen.reload();
  await settled();
  assert.equal(page.srv.reachWaiting.length, waiting + 2);
  await page.srv.releaseReach(0);
  await page.srv.releaseReach(0);
  assert.deepEqual(page.all('.fx-lpart').map((part) => part.dataset.state), ['reading', 'reading'], 'the answers of the reading before are dropped');
  await page.srv.freeReach();
  assert.deepEqual(page.all('.fx-lpart').map((part) => part.dataset.state), ['shown', 'shown']);
  page.done();
});

test('a ladder answer of another snapshot lights "model changed", as the Node\'s own answer does; one of the snapshot the page stands on lights nothing', async (t) => {
  const page = home.mount(t, { hash: focusAddress(UX) });
  await page.read();
  assert.equal(page.changed.hidden, true);
  const other = ladderAnswer(page.p1.ladders.get(UX, 'up'));
  other.gui.snapshotHash = 'b'.repeat(64);
  page.p1.ladders.fix(other);
  await page.open(focusAddress(API));
  assert.equal(page.changed.hidden, true, 'API-001 is of the snapshot the page stands on');
  await page.open(focusAddress(UX));
  assert.equal(page.focusRoot.querySelector('.fx-lpart[data-dir=up]').dataset.state, 'shown');
  assert.equal(page.changed.hidden, false, 'the ladder up of UX-011 was made from another snapshot');
  page.done();
});

test('the card shows both ladders in short: the seven steps (●, ◌, files) and the breaks, every number above 0 a way to its list, a 0 as text', async (t) => {
  const page = mount(t);
  page.srv.ladders.set(TARGET, 'down', WIDE);
  await page.open(focusAddress(UX));
  const ladder = page.root.querySelector('.fx-ladder');
  assert.equal(ladder.getAttribute('aria-label'), R.ladder);
  for (const dir of DIRS) {
    const answer = ladderAnswer(page.srv.ladders.get(UX, dir)).result;
    const part = ladder.querySelector(`.fx-lpart[data-dir=${dir}]`);
    assert.equal(part.querySelector('h4').textContent, R.short[dir]);
    const table = part.querySelector('table.fx-lsteps');
    assert.deepEqual(texts(table.querySelectorAll('thead th')), values.layers, 'a column a layer, L0 to L6');
    assert.equal(table.querySelectorAll('tbody tr').length, STEP_MARKS.length);
    assert.deepEqual(table.querySelectorAll('tbody tr').map((tr) => tr.querySelectorAll('td').length), [7, 7, 7]);
    const cells = table.querySelectorAll('tbody td');
    STEP_MARKS.forEach((mark, row) => values.layers.forEach((layer, col) => {
      const cell = cells[row * 7 + col];
      const n = answer.steps[col][mark];
      assert.equal(cell.textContent, String(n), `${dir} ${layer} ${mark}`);
      const button = cell.querySelector('button');
      assert.equal(Boolean(button), n > 0, 'a number above 0 is a button, a 0 is text');
      if (button) {
        assert.equal(button.dataset.at, `${dir}/${layer}/${mark}`);
        assert.equal(button.getAttribute('aria-label'), R.opens(n, mark, layer, R.short[dir]));
      } else assert.ok(cell.querySelector('.fx-lzero'));
    }));
    const breaks = part.querySelector('.fx-lbreaks');
    if (answer.breaks.total) {
      assert.equal(breaks.textContent, `${R.breaksName} ${answer.breaks.total}`);
      assert.equal(breaks.querySelector('button').dataset.at, `${dir}/all/breaks`);
    } else assert.equal(breaks.textContent, R.noBreakShort);
  }
  // Status by symbol and word, colour for the layer alone.
  assert.deepEqual(texts(ladder.querySelectorAll('tbody th')).slice(0, 3), [`● ${R.mark.confirmed}`, `◌ ${R.mark.suggested}`, R.mark.files]);
  for (const el of ladder.querySelectorAll('*')) assert.deepEqual(Object.keys(el.style.props).filter((name) => !['--lc', '--c', '--ct'].includes(name)), [], nameOf(el));
  page.done();
});

test('every number of a ladder opens its list of the reach, whose total is that number; Back returns to the lens it was pressed in', async (t) => {
  const page = home.mount(t);
  page.p1.ladders.set(TARGET, 'down', WIDE);
  let pressed = 0;
  for (const lens of ['connections', ...DIRS]) {
    await page.open(focusAddress(UX, lens));
    const within = lens === 'connections' ? '.fx-ladder' : '.fx-reach';
    const names = page.all(`${within} button.fx-lnum`, page.focusRoot).map((el) => el.dataset.at);
    // Connections: 8 steps and the breaks down, 3 steps up; down: 8 steps, 3 totals, every Node, the breaks; up: 3 steps, 2 totals, every Node.
    assert.equal(names.length, { connections: 12, down: 13, up: 6 }[lens], lens);
    for (const at of names) {
      const button = page.all(`${within} button.fx-lnum`, page.focusRoot).find((el) => el.dataset.at === at);
      const n = Number(button.textContent);
      const dir = at.split('/')[0];
      assert.equal(n, numberOf(ladderAnswer(page.p1.ladders.get(UX, dir)).result, at), `${lens} ${at}: the number of the answer`);
      await page.press(button);
      const query = queryOf(UX, at);
      assert.equal(page.nav.read(), findAddress({ ...query, offset: 0 }), at);
      assert.equal(total(page), L.total[query.mark === 'files' ? 'files' : 'nodes'](n), `${lens} ${at}: the list has that many rows`);
      pressed += 1;
      await page.back();
      assert.equal(page.nav.read(), focusAddress(UX, lens));
      assert.equal(page.focusRoot.querySelector('.fx-lenses [aria-selected=true]').dataset.at, lens);
    }
  }
  assert.equal(pressed, 31);
  assert.deepEqual(page.p1.order, [`/api/focus/node/${UX}`, ...DIRS.map((dir) => `/api/focus/node/${UX}/reach?dir=${dir}`), `/api/focus/node/${UX}/source`,
    `/api/find?kind=changes&node=${UX}&limit=1`], 'the Node, its ladders and its source are read once in all of this: another lens of the same Node, and Back, ask nothing');
  page.done();
});

test('a ladder that cannot be read says so in one line with [Try again]; the rest of the screen stays, and the retry asks that direction alone', async (t) => {
  const page = mount(t);
  page.srv.errors.set(`${UX}/reach/up`, { code: 'INTERNAL', message: 'boom', status: 500 });
  await page.open(focusAddress(UX));
  const part = page.root.querySelector('.fx-lpart[data-dir=up]');
  assert.equal(part.dataset.state, 'failed');
  const line = part.querySelector('.fx-lfail');
  assert.equal(line.localName, 'p');
  assert.equal(line.getAttribute('role'), 'alert');
  assert.equal(line.dataset.code, 'INTERNAL');
  assert.equal(line.textContent, `${R.failed} INTERNAL ${S.retry}`);
  assert.equal(page.root.querySelector('.fx-lpart[data-dir=down]').dataset.state, 'shown');
  assert.ok(page.group('down', 'L4') && page.group('up', 'L2') !== undefined, 'the groups stay');
  assert.deepEqual(page.calls.failures, ['INTERNAL']);
  // The Reach up lens says the same.
  await page.press(page.act('lens').find((tab) => tab.dataset.at === 'up'));
  assert.equal(page.root.querySelector('.fx-reach .fx-lfail').textContent, `${R.failed} INTERNAL ${S.retry}`);
  await page.back();
  page.srv.errors.delete(`${UX}/reach/up`);
  const asked = page.srv.reaches.length;
  await page.press(page.root.querySelector('.fx-lpart[data-dir=up] [data-act=lretry]'));
  assert.deepEqual(page.srv.ladderPaths().slice(asked), [`/api/focus/node/${UX}/reach?dir=up`]);
  assert.equal(page.root.querySelector('.fx-lpart[data-dir=up]').dataset.state, 'shown');
  same(page.dom.document.activeElement, page.root.querySelector('#fx-lhead-up'), 'the keyboard stays with that part');
  page.done();
});

test('the first drawing of the card holds both parts of the ladder in their place, and the Node is never drawn later for them', async (t) => {
  const page = mount(t);
  page.srv.holdReach();
  await page.open(focusAddress(UX));
  assert.ok(page.root.querySelector('.fx-verdict'), 'the verdict line is drawn with the Node\'s answer');
  assert.deepEqual(page.all('.fx-lpart').map((part) => part.dataset.state), ['reading', 'reading']);
  assert.equal(page.screen.state, 'shown');
  await page.srv.freeReach();
  page.done();
});

// --- the Reach lenses --------------------------------------------------------------------------------------

test('a Reach lens: the steps and the totals with every number a way to its list, the files counted once, the first 10 breaks in words, a way to all of them', async (t) => {
  const page = mount(t);
  page.srv.ladders.set(TARGET, 'down', WIDE);
  await page.open(focusAddress(UX, 'down'));
  const answer = ladderAnswer(page.srv.ladders.get(UX, 'down')).result;
  const lens = page.root.querySelector('.fx-reach');
  assert.equal(lens.querySelector('h4').textContent, R.head.down);
  const rows = lens.querySelectorAll('.fx-rsteps tbody tr');
  assert.deepEqual(rows.map((tr) => tr.querySelector('th').textContent), ['L0', 'L1Business', 'L2', 'L3', 'L4API', 'L5', 'L6'], 'a row a layer, with its name');
  rows.forEach((tr, at) => assert.deepEqual(texts(tr.querySelectorAll('td')), STEP_MARKS.map((mark) => String(answer.steps[at][mark]))));
  const foot = lens.querySelector('.fx-rsteps tfoot tr');
  assert.deepEqual(texts(foot.querySelectorAll('td')), STEP_MARKS.map((mark) => String(answer.total[mark])));
  assert.equal(foot.querySelector('th').textContent, R.total);
  const sum = answer.steps.reduce((n, step) => n + step.files, 0);
  assert.equal(answer.total.files, sum - 1, 'one file is bound to Nodes of two layers');
  assert.ok(texts(lens.querySelectorAll('.fx-rnote')).includes(R.filesFewer(sum, answer.total.files)), 'said where the files of all layers are fewer than the steps');
  assert.ok(texts(lens.querySelectorAll('.fx-rnote')).includes(`${R.every} ${answer.total.nodes}`));
  // The breaks: the true total, the first 10 nearest first, why each one is a break, the review entry.
  const block = lens.querySelector('.fx-breaks');
  assert.equal(block.querySelector('h5').textContent, `${R.breaksName} 12`);
  const breaks = block.querySelectorAll('.fx-brk');
  assert.equal(breaks.length, BREAKS_MAX);
  assert.deepEqual(breaks.map((li) => li.querySelector('.key').textContent), answer.breaks.rows.map((row) => row.key));
  breaks.forEach((li, at) => {
    const row = answer.breaks.rows[at];
    assert.equal(li.querySelector('.fx-bwhy').textContent, breakWords(row.why).join(' · '));
    assert.equal(li.querySelector('.fx-st').textContent, { confirmed: '●', suggested: '◌' }[row.why.basis], 'the basis by symbol');
    const review = li.querySelector('[data-act=breview]');
    assert.equal(Boolean(review), Boolean(row.why.review));
    if (review) {
      assert.equal(review.textContent, R.review(row.why.review.suggested));
      assert.equal(review.getAttribute('title'), R.reviewTitle(row.why.review.suggested, row.key));
    }
  });
  const reviewed = breaks.findIndex((li) => li.querySelector('[data-act=breview]'));
  assert.ok(reviewed >= 0);
  await page.press(breaks[reviewed].querySelector('[data-act=breview]'));
  assert.deepEqual(page.calls.review, [values.addresses.review.replace('{dir}', 'down').replace('{target}', UX).replace('{id}', answer.breaks.rows[reviewed].id)]);
  // The names of the two Nodes go with it: the Review tab's head names the way by them (its address carries IDs).
  const named = answer.breaks.rows[reviewed];
  assert.deepEqual(page.calls.reviewNames, [[[UX, `${WHOLE.result.target.key} ${WHOLE.result.target.title}`], [named.id, `${named.key} ${named.title}`]]]);
  const all = block.querySelector('[data-act=allbreaks]');
  assert.equal(all.textContent, R.allBreaks(12));
  await page.press(all);
  assert.deepEqual(page.calls.lists.slice(-1), [{ kind: 'reach', node: UX, dir: 'down', mark: 'breaks' }]);
  // Colour for the layer alone; the status of a row by its symbol and a word.
  for (const el of lens.querySelectorAll('*')) assert.deepEqual(Object.keys(el.style.props).filter((name) => !['--lc', '--c', '--ct'].includes(name)), [], nameOf(el));
  page.done();
});

test('the breaks in words: what is missing, how far, by what basis, the suggested bindings that close it; no "all" link at 10 or fewer', async (t) => {
  for (const strings of [EN, KO]) {
    const words = breakWords({ kind: 'break', depth: 2, basis: 'confirmed', missing: ['implements', 'verifies'], suggestedBindings: 3, review: null }, strings);
    const W = strings.focus.reach;
    assert.deepEqual(words, [W.missing(`${W.needs.implements}, ${W.needs.verifies}`), W.depth(2), W.basis.confirmed, W.bindings(3)]);
    assert.deepEqual(breakWords({ kind: 'break', depth: 1, basis: 'suggested', missing: ['verifies'], suggestedBindings: 0, review: null }, strings),
      [W.missing(W.needs.verifies), W.depth(1), W.basis.suggested], 'no binding to confirm, nothing said of one');
  }
  const page = mount(t);
  page.srv.ladders.set(TARGET, 'down', { steps: { L4: [6, 4, 0] }, breaks: BREAKS_MAX });
  await page.open(focusAddress(UX, 'down'));
  assert.equal(page.all('.fx-brk').length, BREAKS_MAX);
  assert.equal(page.act('allbreaks').length, 0, 'every break is here');
  assert.ok(!texts(page.all('.fx-rnote')).some((line) => line.includes(R.filesOnce) || line.startsWith(R.filesFewer(0, 0).slice(0, 20))), 'no files, nothing said of them');
  page.done();
});

test('an empty reach says what it means, in the card and in its lens; a reach without a break says that too', async (t) => {
  const page = mount(t);
  page.srv.ladders.set(TARGET, 'up', { steps: {} });
  page.srv.ladders.set(TARGET, 'down', { steps: { L4: [2, 0, 1] } });
  await page.open(focusAddress(UX));
  assert.equal(reachEmpty(ladderAnswer(page.srv.ladders.get(UX, 'up')).result), true);
  const up = page.root.querySelector('.fx-lpart[data-dir=up]');
  assert.equal(up.dataset.state, 'empty');
  assert.equal(up.querySelector('.fx-lnote').textContent, R.empty.up);
  assert.equal(up.querySelector('table'), null, 'no row of zeros');
  await page.open(focusAddress(UX, 'up'));
  assert.equal(page.root.querySelector('.fx-reach .fx-rempty').textContent, R.empty.up);
  assert.equal(page.root.querySelector('.fx-reach table'), null);
  await page.open(focusAddress(UX, 'down'));
  assert.equal(page.root.querySelector('.fx-breaks .note').textContent, R.noBreaks);
  assert.equal(page.root.querySelector('.fx-breaks h5').textContent, `${R.breaksName} 0`);
  assert.equal(page.root.querySelector('.fx-breaks ul'), null);
  assert.ok(texts(page.all('.fx-rnote')).includes(R.filesOnce), 'the files of all layers count each once: said once, where the sum is the same');
  assert.equal(R.empty.down, 'Nothing rests on this Node.');
  assert.equal(R.empty.up, 'This Node rests on nothing.');
  page.done();
});

test('a ladder whose break titles were cut carries the mark P1 and P2 use', async (t) => {
  const page = mount(t);
  const cut = sample('ladder', 'break titles cut to stay within the cap');
  page.srv.ladders.fix({ ...cut, result: { ...cut.result, target: { ...cut.result.target, ...TARGET } } });
  await page.open(focusAddress(UX, cut.result.dir));
  const mark = page.root.querySelector('.fx-reach .fx-cut');
  assert.equal(mark.textContent, S.focus.cutChars(cut.result.cut.chars));
  assert.equal(mark.getAttribute('role'), 'note');
  assert.deepEqual(page.all('.fx-brk .fx-title').map((el) => el.textContent), cut.result.breaks.rows.map((row) => row.title), 'the titles as the server cut them');
  page.done();
});

test('a ladder part starts as reading; the state of a part is read from its answer', () => {
  const ladder = newLadder('n_x');
  assert.deepEqual(ladder, { id: 'n_x', down: { state: 'reading', answer: null, error: null, asking: null }, up: { state: 'reading', answer: null, error: null, asking: null } });
  assert.equal(reachEmpty({ total: { confirmed: 0, suggested: 0, files: 0 } }), true);
  assert.equal(reachEmpty({ total: { confirmed: 0, suggested: 1, files: 0 } }), false);
  assert.deepEqual(reachQuery('n_x', 'up'), { kind: 'reach', node: 'n_x', dir: 'up' });
  assert.deepEqual(reachQuery('n_x', 'down', { layer: 'L4', mark: 'files' }), { kind: 'reach', node: 'n_x', dir: 'down', layer: 'L4', mark: 'files' });
});

test('the Reach lens draws the server\'s count of every Node reached and adds nothing up; a press opens the list with no mark', async (t) => {
  const page = mount(t);
  const answer = ladderAnswer(reachOf(TARGET, 'down', { steps: { L4: [6, 3, 4] } }));
  assert.equal(answer.result.total.nodes, 9);
  answer.result.total.nodes = 41; // not confirmed + suggested: a page that added them up would draw 9
  page.srv.ladders.fix(answer);
  await page.open(focusAddress(UX, 'down'));
  const every = page.act('rnum').find((el) => el.dataset.at === 'down/all/all');
  assert.equal(every.textContent, '41');
  assert.equal(every.getAttribute('aria-label'), R.opens(41, null, null, R.short.down));
  assert.ok(texts(page.all('.fx-rnote')).includes(`${R.every} 41`));
  await page.press(every);
  assert.deepEqual(page.calls.lists.slice(-1), [reachQuery(UX, 'down')]);
  assert.deepEqual(page.srv.faults, ['total.nodes=41 is not every Node reached (9)'], 'the stand-in knows the server never answers so');
});

// --- the caps the page holds whatever an answer carries ---------------------------------------------------
// The server sets the caps and its answers keep them (the stand-in faults an answer that does not); the page
// holds them as well, as it does for P1's groups and P2's lists, and its ways to the rest name the answer's totals.

test('the page\'s caps of the new screens are the contract\'s values, name for name', () => {
  assert.deepEqual(Object.keys(LENS_CAPS).sort(), ['bindingsMax', 'breaksMax', 'deviatesRows', 'foldersMax', 'groupRows', 'issuesMax', 'matchedMax', 'patternsMax', 'rulesMax',
    'steps', 'unitsMax']);
  for (const [name, most] of Object.entries(LENS_CAPS)) assert.equal(most, values[name], name);
  assert.equal(STEPS, values.layers.length);
});

// A ladder answer over the caps: 8 steps (an eighth with files the seven do not have) and 12 break rows.
function overLadder() {
  const answer = ladderAnswer(reachOf(TARGET, 'down', { steps: { L4: [9, 6, 2] }, breaks: 12 }));
  const { result } = answer;
  const last = result.breaks.rows[result.breaks.rows.length - 1];
  for (const n of [1, 2]) result.breaks.rows.push({ ...structuredClone(last), id: `${last.id}x${n}`, key: `${last.key}x${n}` });
  result.steps.push({ ...structuredClone(result.steps[6]), layer: 'L7', confirmed: 1, files: 3 });
  return answer;
}
// The stand-in says the answer is over a cap of the contract; the page read no field the answer lacks and no listener threw.
const overCap = (page) => {
  assert.ok(page.srv.faults.length > 0, 'the answer is over a cap of the contract');
  assert.deepEqual(page.srv.faults.filter((fault) => /^(the page read|a listener threw)/.test(fault)), []);
};

test('the card\'s ladder draws one step a layer, 7, whatever the answer carries', async (t) => {
  const page = mount(t);
  page.srv.ladders.fix(overLadder());
  await page.open(focusAddress(UX));
  const grid = page.root.querySelector('.fx-lpart[data-dir=down] .fx-lsteps');
  assert.deepEqual(texts(grid.querySelectorAll('thead th')), values.layers);
  grid.querySelectorAll('tbody tr').forEach((tr) => assert.equal(tr.querySelectorAll('td').length, STEPS));
  overCap(page);
});

test('the Reach lens draws one row a layer, 7, whatever the answer carries, and sums the files of those rows', async (t) => {
  const page = mount(t);
  const answer = overLadder();
  page.srv.ladders.fix(answer);
  await page.open(focusAddress(UX, 'down'));
  const lens = page.root.querySelector('.fx-reach');
  assert.deepEqual(lens.querySelectorAll('.fx-rsteps tbody tr').map((tr) => tr.querySelector('th .pill').textContent), values.layers);
  assert.equal(answer.result.total.files, 2);
  assert.ok(texts(lens.querySelectorAll('.fx-rnote')).includes(R.filesOnce), 'the 2 files of the seven steps are the 2 of the reach');
  overCap(page);
});

test('the Reach lens draws 10 break rows whatever the answer carries; the way to all of them names the answer\'s total', async (t) => {
  const page = mount(t);
  const answer = overLadder();
  page.srv.ladders.fix(answer);
  await page.open(focusAddress(UX, 'down'));
  const block = page.root.querySelector('.fx-breaks');
  assert.equal(answer.result.breaks.rows.length, 12);
  assert.deepEqual(block.querySelectorAll('.fx-brk').map((li) => li.querySelector('.key').textContent), answer.result.breaks.rows.slice(0, BREAKS_MAX).map((row) => row.key));
  const all = block.querySelector('[data-act=allbreaks]');
  assert.equal(all.textContent, R.allBreaks(12));
  await page.press(all);
  assert.deepEqual(page.calls.lists.slice(-1), [{ kind: 'reach', node: UX, dir: 'down', mark: 'breaks' }]);
  overCap(page);
});

// The largest ladder answers the contract allows, in both directions: Nodes in every layer of the
// direction, more breaks than the ladder carries. A row is every list item and table row of the screen
// (the path is in the bar, as on the page), a line a group's static line; a screen of the tab draws at
// most focusRows rows and groupsMax lines (docs/gui.md: 170 and 20).
test('a Reach lens at its largest, down and up, draws at most 170 rows and 20 lines', async (t) => {
  for (const dir of DIRS) {
    const page = mount(t, { bar: true });
    page.srv.ladders.set(TARGET, 'down', { steps: { L4: [9, 6, 4], L5: [9, 6, 4], L6: [9, 6, 4] }, shared: 1, breaks: 15 });
    page.srv.ladders.set(TARGET, 'up', { steps: { L0: [3, 1, 2], L1: [9, 6, 4], L2: [9, 6, 4] }, shared: 1, breaks: 15 });
    await page.open(focusAddress(UX, dir));
    const lens = page.root.querySelector('.fx-reach');
    assert.equal(lens.querySelectorAll('.fx-rsteps tbody tr').length, STEPS, dir);
    assert.equal(lens.querySelectorAll('.fx-brk').length, BREAKS_MAX, dir);
    const rows = page.all('li').length + page.all('tbody tr').length;
    assert.ok(rows >= STEPS + BREAKS_MAX && rows <= SOURCE.values.focusRows, `${dir}: ${rows} rows`);
    assert.ok(page.all('.fx-line').length <= SOURCE.values.groupsMax, dir);
    page.done();
  }
});

// --- the outline of headings ------------------------------------------------------------------------------

// The headings under an element in the order a screen reader reads them: [level, text].
const outline = (el) => el.children.flatMap((child) => (/^h[1-6]$/.test(child.localName) ? [[Number(child.localName[1]), child.textContent]] : outline(child)));
// Going down the outline, no level is skipped: a heading is at most one level under the one before it.
const noLevelSkipped = (heads, words) => heads.forEach(([level], at) => assert.ok(!at || level <= heads[at - 1][0] + 1,
  `${words}: ${heads[at][1]} (h${level}) after ${heads[at - 1] && heads[at - 1][1]} (h${heads[at - 1] && heads[at - 1][0]})`));

test('the outline of the Connections lens and of the Reach lens skips no level: the ladders on the card stand under its title', async (t) => {
  const page = mount(t);
  await page.open(focusAddress(UX));
  const heads = outline(page.root);
  assert.deepEqual(heads.slice(0, 3), [[3, WHOLE.result.target.title], [4, R.short.down], [4, R.short.up]]);
  assert.deepEqual(heads.slice(3).map(([level]) => level).filter((level) => level < 5), [4, 4], 'the two columns');
  noLevelSkipped(heads, 'Connections');
  await page.press(tabs(page.root).find((tab) => tab.dataset.at === 'down'));
  const reach = outline(page.root);
  assert.deepEqual(reach.map(([level]) => level), [3, 4, 5]);
  noLevelSkipped(reach, 'Reach down');
  page.done();
});

// --- the lists of the reach --------------------------------------------------------------------------------

test('a list of the reach: its subject leads back to the ladder at its lens, its rows say why in words, its command is the server\'s, and it pages', async (t) => {
  const page = home.mount(t);
  page.p1.ladders.set(TARGET, 'down', { steps: { L4: [60, 2, 3] }, breaks: 3 });
  await page.open(`#find/reach?node=${UX}&dir=down`);
  assert.deepEqual(page.srv.last().params, { kind: 'reach', node: UX, dir: 'down', limit: 50 });
  assert.equal(total(page), L.total.nodes(62));
  assert.equal(page.rows().length, 50);
  assert.ok(page.findRoot.querySelector('.fl-pager'));
  const cli = page.findRoot.querySelector('.fl-cli');
  assert.ok(cli.querySelector('.cli').textContent.includes(UX), 'the command of the server, for this Node');
  assert.equal(cli.querySelector('.note').textContent, L.fieldList, 'the field is the whole list: the number is its length');
  const why = page.rows()[0].querySelector('.fl-why').textContent;
  assert.ok(why.startsWith(`${R.depth(1)} · ${R.basis.confirmed} · ${L.reachWhy.via} `), why);
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(page.rows().length, 12);
  // Its subject: back to the ladder, at the Reach down lens.
  const subject = page.findRoot.querySelector('.fl-subject [data-act=subject]');
  assert.equal(subject.getAttribute('title'), L.subject.ladder(TARGET.key));
  await page.press(subject);
  assert.deepEqual(page.calls.addresses, [focusAddress(UX, 'down')]);
  assert.equal(page.nav.read(), focusAddress(UX, 'down'));
  assert.equal(page.focusRoot.querySelector('.fx-lenses [aria-selected=true]').dataset.at, 'down');
  assert.ok(page.focusRoot.querySelector('.fx-reach[data-dir=down]'));
  // Upward, or narrowed to a layer: no command prints it.
  await page.open(`#find/reach?node=${UX}&dir=up`);
  assert.equal(page.findRoot.querySelector('.fl-cli').textContent, L.noCommand);
  // The breaks: why in words and the review entry; the files: their bindings.
  await page.open(`#find/reach?node=${UX}&dir=down&mark=breaks`);
  assert.equal(total(page), L.total.nodes(3));
  const reach = page.p1.ladders.get(UX, 'down');
  page.rows().forEach((row, at) => assert.equal(row.querySelector('.fl-why').textContent, breakWords({ kind: 'break', ...reach.nodes.filter((n) => n.missing.length)[at], missing: ['implements'] }).join(' · ')));
  await page.open(`#find/reach?node=${UX}&dir=down&layer=L4&mark=files`);
  assert.equal(total(page), L.total.files(3));
  assert.ok(page.rows().every((row) => row.classList.contains('fl-file') && row.querySelector('.fl-why').textContent === L.reachWhy.bound(1)));
  page.done();
});

// --- the workflows ----------------------------------------------------------------------------------------

test('the workflows: the launcher\'s number opens the workflows with a break and its "of" all of them; a row shows its reach and opens at Reach down; a break leads to the Review tab', async (t) => {
  const page = home.mount(t);
  await page.read();
  const launcher = page.srv.home.result.launchers.find((entry) => entry.key === 'workflows');
  assert.deepEqual([launcher.opens, launcher.ofOpens], [values.launcher.opens, values.launcher.ofOpens]);
  await page.press(page.act('hm-launch').find((el) => el.dataset.at === 'workflows'));
  assert.equal(page.nav.read(), '#find/workflows?breaks=some');
  assert.equal(total(page), L.total.nodes(launcher.number), 'the number is the total of the list it opens');
  await page.back();
  await page.press(page.act('hm-launch').find((el) => el.dataset.at === 'workflows/of'));
  assert.equal(page.nav.read(), '#find/workflows');
  assert.equal(total(page), L.total.nodes(launcher.of));
  await page.back();
  await page.press(page.act('hm-launch').find((el) => el.dataset.at === 'workflows'));
  // A row: its four numbers, each the total of the list it opens.
  const row = page.rows()[0];
  const numbers = row.querySelectorAll('.fl-reach .fl-cnum');
  assert.equal(numbers.length, 4);
  const id = 'n_l1_000';
  const reach = { confirmed: 4, suggested: 1, files: 3, breaks: 1 }; // home-standin workflowRows, the first workflow
  assert.deepEqual(numbers.map((el) => el.textContent), values.reachMarks.map((mark) => `${L.reachMark[mark]} ${reach[mark]}`));
  for (const mark of values.reachMarks) {
    await page.press(page.at('reach', `0/${mark}`, page.findRoot));
    assert.equal(page.nav.read(), findAddress({ kind: 'reach', node: id, dir: 'down', mark, offset: 0 }));
    assert.equal(total(page), L.total[mark === 'files' ? 'files' : 'nodes'](reach[mark]), mark);
    await page.back();
  }
  // The same four numbers, with the break nearest to the workflow reached through a suggested Edge.
  page.srv.reaches.set({ id, key: 'BIZ-000', title: 'Node 0 of L1', layer: 'L1', type: 'workflow', lifecycle: 'approved' }, 'down', { steps: { L2: [0, 1, 0], L3: [4, 0, 3] }, breaks: 1 });
  page.p1.nodes.set(id, entryOf({ target: { id, key: page.rows()[0].querySelector('.key').textContent, title: 'Node 0 of L1', layer: 'L1', type: 'workflow', lifecycle: 'approved' } }));
  await page.press(page.at('row', '0', page.findRoot));
  assert.deepEqual(page.calls.entries, ['workflows']);
  assert.equal(page.nav.read(), focusAddress(id, 'down'), 'the workflow at Reach down');
  const lens = page.focusRoot.querySelector('.fx-reach[data-dir=down]');
  assert.ok(lens);
  assert.deepEqual(texts(lens.querySelectorAll('.fx-rsteps tfoot td')), ['4', '1', '3'], 'the ladder has the row\'s numbers');
  assert.equal(lens.querySelector('.fx-breaks h5').textContent, `${R.breaksName} 1`);
  await page.press(lens.querySelector('[data-act=breview]'));
  const brk = page.p1.ladders.get(id, 'down').nodes[0];
  assert.deepEqual(page.calls.review, [values.addresses.review.replace('{dir}', 'down').replace('{target}', id).replace('{id}', brk.id)]);
  const workflow = [id, `${page.p1.nodes.get(id).answer.result.target.key} Node 0 of L1`]; // the Node as the screen's answer names it
  assert.deepEqual(page.calls.reviewNames, [[workflow, [brk.id, `${brk.key} ${brk.title}`]]], 'with the names of both Nodes');
  // The same entry in the list of the breaks: the address of the answer, with the names of the list's subject and of the row.
  await page.open(`#find/reach?node=${id}&dir=down&mark=breaks`);
  await page.press(page.rows()[0].querySelector('[data-act=review]'));
  assert.deepEqual(page.calls.review.at(-1), brk.review.address);
  assert.deepEqual(page.calls.reviewNames.at(-1), [[id, 'BIZ-000 Node 0 of L1'], [brk.id, `${brk.key} ${brk.title}`]], 'the subject as the list\'s answer names it');
  await page.back();
  // Back to the list, and to the workflow at its lens.
  await page.back();
  assert.equal(page.nav.read(), '#find/workflows?breaks=some');
  await page.back(1);
  assert.equal(page.focusRoot.querySelector('.fx-lenses [aria-selected=true]').dataset.at, 'down');
  page.done();
});

test('the strings of the lenses and of the reach are in both languages with the same keys', () => {
  const keys = (object) => Object.keys(object).sort();
  for (const part of ['lens', 'reach']) assert.deepEqual(keys(KO.focus[part]), keys(EN.focus[part]));
  for (const part of ['name', 'title']) assert.deepEqual(keys(KO.focus.lens[part]), LENSES.slice().sort());
  assert.deepEqual(keys(KO.focus.reach.empty), DIRS.slice().sort());
  assert.deepEqual(keys(EN.focus.reach.mark), STEP_MARKS.slice().sort());
  assert.deepEqual(keys(KO.focus.reach.needs), values.expectations.slice().sort());
  assert.deepEqual(keys(KO.focus.reach.basis), values.bases.slice().sort());
  assert.equal(KO.focus.lens.name.down, '도달 ↓');
  assert.equal(KO.focus.lens.name.up, '도달 ↑');
  assert.equal(KO.focus.lens.name.scope, '규칙 범위');
  assert.equal(KO.focus.lens.name.connections, '연결');
});
