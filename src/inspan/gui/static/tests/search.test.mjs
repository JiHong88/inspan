import assert from 'node:assert/strict';
import test from 'node:test';

import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';
import { RECENT_KEY, RECENT_MAX, ResultGuard, SearchBox, headText, labelRanges, markParts, openedNode, recentAdd, recentKey, recentRead, recentWrite,
  requestKey, revealTop, rowKey, searchLines, sliceRanges, snippetInPlace } from '../search.mjs';
import { installDom, settled } from './fake-dom.mjs';
import { CONTRACT, requestFaults, sample } from './source-contract.mjs';

const node = (id, extra = {}) => ({ kind: 'node', id, key: id.toUpperCase(), title: `Title ${id}`, layer: 'L2', type: 'requirement',
  edges: { confirmed: 1, suggested: 0 }, snippet: { field: 'title', text: `Title ${id}`, ranges: [[0, 5]] }, ...extra });
const label = (id) => ({ id, key: id.toUpperCase(), title: `Title ${id}`, layer: 'L4', type: 'api' });
const file = (id, nodes, extra = {}) => ({ kind: 'file', id, path: `src/${id}.py`, name: `${id}.py`, units: [], unitMatches: 0, unitTotal: 0,
  nodes, nodeTotal: nodes.length, snippet: { field: 'path', text: `src/${id}.py`, ranges: [[4, 5]] }, ...extra });
const sec = (id, nodes, extra = {}) => ({ kind: 'section', id, path: `docs/${id}.md`, heading: `H ${id}`, nodes, nodeTotal: nodes.length, snippet: null, ...extra });
const group = (kind, rows, extra = {}) => ({ kind, available: true, total: rows.filter((row) => !row.partial).length,
  partialTotal: rows.filter((row) => row.partial).length, offset: 0, rows, more: 0, ...extra });
const view = (extra) => ({ mode: 'all', text: 'q', groups: [], recent: [], expanded: new Set(), ...extra });
const shape = (lines) => lines.map((line) => [line.type, line.item ? 'item' : '-', line.group || '-'].join(' '));

test('highlight ranges count code points, are clipped, and leave the rest as plain text', () => {
  assert.deepEqual(markParts('출고 지시 수신', [[0, 2], [3, 5]]),
    [{ text: '출고', mark: true }, { text: ' ', mark: false }, { text: '지시', mark: true }, { text: ' 수신', mark: false }]);
  // An emoji is one code point but two UTF-16 units: the server's offsets still land on the word.
  assert.deepEqual(markParts('📦 출고', [[2, 4]]), [{ text: '📦 ', mark: false }, { text: '출고', mark: true }]);
  assert.deepEqual(markParts('abc', [[1, 9], [0, 2]]), [{ text: 'a', mark: false }, { text: 'bc', mark: true }], 'past the end and overlapping');
  assert.deepEqual(markParts('abc', null), [{ text: 'abc', mark: false }]);
  assert.deepEqual(markParts('', [[0, 2]]), []);
});

test('a path highlight is cut into the folder and the file name', () => {
  // backend/OutboundService.java, "ound/Outb" marked: the folder keeps its tail, the name its head.
  const ranges = [[4, 13]];
  assert.deepEqual(sliceRanges(ranges, 0, 8), [[4, 8]]);
  assert.deepEqual(sliceRanges(ranges, 8, 20), [[0, 5]]);
  assert.deepEqual(sliceRanges([[0, 2]], 8, 20), []);
});

test('a snippet marks a label only when it shows that label whole', () => {
  const row = node('a');
  assert.deepEqual(labelRanges(row, 'title', row.title), [[0, 5]]);
  assert.equal(labelRanges(row, 'key', row.key), null);
  assert.equal(labelRanges({ ...row, snippet: { field: 'title', text: '…cut title…', ranges: [[1, 3]] } }, 'title', row.title), null);
  assert.equal(snippetInPlace(row), true);
  assert.equal(snippetInPlace({ ...row, snippet: { field: 'content', pointer: '/rules/0', text: 'x', ranges: [] } }), false);
  assert.equal(snippetInPlace(file('a', [], { units: ['run'], snippet: { field: 'unit', text: 'run', ranges: [[0, 3]] } })), true);
  assert.equal(snippetInPlace({ kind: 'section', path: 'a.md', heading: '', snippet: { field: 'path', text: 'a.md', ranges: [] } }), true);
});

test('group heads count full and partial matches in both languages', () => {
  const g = { kind: 'node', total: 12, partialTotal: 88 };
  assert.equal(headText(g, en.S), 'Nodes 12 · partial matches 88');
  assert.equal(headText(g, ko.S), 'Node 12 · 일부 일치 88');
  assert.equal(headText({ kind: 'file', total: 3, partialTotal: 0 }, ko.S), '파일 3');
});

test('lines: groups with heads, partial rows under a divider, and "N more" per group', () => {
  const lines = searchLines(view({ groups: [
    group('node', [node('a'), node('b', { partial: true }), node('c', { partial: true })], { more: 30 }),
    group('file', []),
    { kind: 'section', available: false, total: 0, partialTotal: 0, offset: 0, rows: [], more: 0 }] }), en.S);
  assert.deepEqual(shape(lines), ['head - node', 'node item node', 'divider - node', 'node item node', 'node item node', 'more item node']);
  assert.equal(lines[0].text, 'Nodes 1 · partial matches 2');
  assert.deepEqual([lines[1].partial, lines[3].partial], [false, true]);
  assert.deepEqual([lines[5].kind, lines[5].count], ['node', 30]);
});

test('lines: a file row is one line, whose pick opens the file\'s screen; a section row opens its Nodes in place, and without Nodes stays shut', () => {
  const bound = file('svc', [label('x'), label('y')], { nodeTotal: 7 });
  const bare = file('lone', []);
  const section = { kind: 'section', id: 'sec_1', path: 'a.md', heading: 'H', nodes: [label('z')], nodeTotal: 1, snippet: null };
  const groups = [group('file', [bound, bare]), group('section', [section])];
  const shut = searchLines(view({ groups }), en.S);
  assert.deepEqual(shape(shut), ['head - file', 'file item file', 'file item file', 'head - section', 'toggle item section']);
  assert.deepEqual([shut[1].row, shut[2].row, shut[4].open], [bound, bare, false]);
  // A file has no Nodes under it here, opened or not: they are listed on its screen.
  const open = searchLines(view({ groups, expanded: new Set([rowKey(bound), rowKey(bare), rowKey(section)]) }), en.S);
  assert.deepEqual(shape(open), ['head - file', 'file item file', 'file item file', 'head - section', 'toggle item section', 'node item section']);
  assert.equal(open[4].open, true);
  assert.deepEqual([open[5].tab, open[5].child, 'file' in open[5]], ['source', true, false], 'a Node of a section shows its source, and names no file');
  // The note says what is true: more Nodes exist and this list does not show them. Opening one of the
  // listed Nodes does not show the others, and a section's Nodes come from it, they are not "bound".
  const wide = { ...section, nodeTotal: 3 };
  for (const table of [en.S, ko.S]) {
    const notes = searchLines(view({ groups: [group('file', [bound]), group('section', [wide])],
      expanded: new Set([rowKey(bound), rowKey(wide)]) }), table).filter((line) => line.type === 'note').map((line) => line.text);
    assert.deepEqual(notes, [table.search.moreNodes.section(2)]);
    assert.deepEqual(Object.keys(table.search.moreNodes), ['section'], 'no note for a file: its Nodes are on its screen');
    for (const text of notes) assert.doesNotMatch(text, /open any Node|모두 보입니다/);
  }
  assert.match(en.S.search.moreNodes.section(4), /^4 more Nodes come from this section/);
  assert.doesNotMatch(en.S.search.moreNodes.section(4), /bound/);
});

test('lines: one kind paged, an empty answer, an unavailable section group, and recent Nodes', () => {
  const paged = searchLines(view({ mode: 'kind', groups: [group('node', [node('a'), node('b')], { more: 12 })] }), en.S);
  assert.deepEqual(shape(paged), ['back item -', 'head - node', 'node item node', 'node item node', 'page item node']);
  const none = searchLines(view({ text: '없는말', groups: [group('node', []), group('file', [])] }), ko.S);
  assert.deepEqual(none.map((line) => [line.type, line.text]), [['empty', '“없는말”와 일치하는 것이 없습니다.']]);
  const lost = searchLines(view({ groups: [group('node', [node('a')]),
    { kind: 'section', available: false, total: 0, partialTotal: 0, offset: 0, rows: [], more: 0, error: { code: 'INVALID_INPUT', message: 'input file not found: x' } }] }), en.S);
  assert.deepEqual(shape(lost), ['head - node', 'node item node', 'note - -']);
  assert.match(lost[2].text, /input file not found/);
  const recent = searchLines(view({ mode: 'recent', recent: [label('a'), label('b')] }), en.S);
  assert.deepEqual(shape(recent), ['head - recent', 'node item recent', 'node item recent']);
  assert.deepEqual(searchLines(view({ mode: 'recent' }), en.S), [], 'nothing opened yet: no list');
  // The request failed: the rows it had are not listed, one row asks again.
  const failed = searchLines(view({ mode: 'failed', groups: [group('node', [node('a')])] }), ko.S);
  assert.deepEqual(failed.map((line) => [line.type, Boolean(line.item), line.text]), [['empty', false, ko.S.search.failed], ['retry', true, undefined]]);
});

test('stale rows cannot be chosen; Enter pressed meanwhile applies to the fresh answer', () => {
  const guard = new ResultGuard();
  assert.equal(guard.fresh, false);
  assert.equal(guard.pressEnter(), false, 'nothing asked yet');
  guard.want(requestKey('입고'));
  assert.equal(guard.fresh, false);
  assert.equal(guard.arrive(requestKey('입고')), 'show');
  assert.equal(guard.fresh, true);
  assert.equal(guard.pressEnter(), true);
  // The text changes: the rows for 입고 are still drawn but answer nothing now.
  guard.want(requestKey('반품'));
  assert.equal(guard.fresh, false);
  assert.equal(guard.pressEnter(), false, 'Enter must not open a row of the old text');
  assert.equal(guard.arrive(requestKey('입고')), 'ignore', 'a late answer to the old text is dropped');
  assert.equal(guard.fresh, false);
  assert.equal(guard.arrive(requestKey('반품')), 'choose', 'the waiting Enter applies to the fresh rows');
  assert.equal(guard.arrive(requestKey('반품')), 'show', 'and only once');
  // Typing on after Enter: that Enter was for the text before, so nothing is chosen later.
  guard.want(requestKey('반품 접'));
  assert.equal(guard.pressEnter(), false);
  guard.want(requestKey('반품 접수'));
  assert.equal(guard.arrive(requestKey('반품 접수')), 'show');
  // A failed request forgets the waiting Enter and ends the waiting, until the text is asked again.
  guard.want(requestKey('x'));
  guard.pressEnter();
  assert.deepEqual([guard.waiting, guard.failed], [true, null]);
  guard.fail(requestKey('older'), 'NETWORK');
  assert.deepEqual([guard.waiting, guard.failed, guard.enter], [true, null, true], 'a failure of another text is not this text\'s');
  guard.fail(requestKey('x'), 'NETWORK');
  assert.deepEqual([guard.waiting, guard.failed, guard.fresh], [false, 'NETWORK', false]);
  assert.equal(guard.pressEnter(), false);
  assert.equal(guard.enter, false, 'no answer is due, so Enter does not wait for one');
  guard.want(requestKey('x')); // asked again
  assert.deepEqual([guard.waiting, guard.failed], [true, null]);
  guard.fail(requestKey('x'));
  assert.equal(guard.failed, 'ERROR', 'an error without a code still ends the waiting');
  guard.fail(requestKey('x'), 'TIMEOUT');
  assert.equal(guard.arrive(requestKey('x')), 'show');
  assert.deepEqual([guard.waiting, guard.failed], [false, null]);
  // One kind's page is another request than the grouped answer of the same text.
  assert.notEqual(requestKey('출고', 'node'), requestKey('출고'));
  // Turning away (Esc, the list closing) drops the waiting Enter: the answer is shown, nothing is chosen.
  guard.want(requestKey('출고'));
  assert.equal(guard.pressEnter(), false);
  guard.cancel();
  assert.equal(guard.arrive(requestKey('출고')), 'show');
  // A request a row of the list made ("N more", "all results") never arms Enter: pressed again it is a repeat.
  guard.want(requestKey('출고', 'node'), { typed: false });
  assert.equal(guard.pressEnter(), false);
  assert.equal(guard.enter, false);
  assert.equal(guard.arrive(requestKey('출고', 'node')), 'show');
  assert.equal(guard.pressEnter(), true, 'once the rows are here Enter chooses as always');
  // The model was read again: the drawn rows answer nothing until the same text is asked once more.
  guard.forget();
  assert.equal(guard.fresh, false);
  assert.equal(guard.arrive(requestKey('출고', 'node')), 'show');
  assert.equal(guard.fresh, true);
});

test('recent Nodes: newest first, no duplicates, capped, and safe without storage', () => {
  let list = [];
  for (let i = 0; i < 10; i += 1) list = recentAdd(list, { ...label(`n${i}`), edges: { confirmed: 1 }, snippet: {} });
  assert.equal(list.length, RECENT_MAX);
  assert.deepEqual(Object.keys(list[0]), ['id', 'key', 'title', 'layer', 'type'], 'only the label is kept');
  assert.equal(list[0].id, 'n9');
  list = recentAdd(list, label('n5'));
  assert.deepEqual(list.slice(0, 2).map((item) => item.id), ['n5', 'n9']);
  assert.equal(list.length, RECENT_MAX);
  assert.deepEqual(list.map((item) => item.id), ['n5', 'n9', 'n8', 'n7', 'n6', 'n4', 'n3', 'n2'], 'a Node opened again moves to the front; it is not listed twice');
  assert.equal(recentAdd(list, null), list);
  const store = new Map();
  const storage = { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  assert.equal(recentWrite(storage, list), true);
  assert.deepEqual(recentRead(storage), list);
  store.set(RECENT_KEY, '{"not":"a list"}');
  assert.deepEqual(recentRead(storage), []);
  store.set(RECENT_KEY, '[{"id":"n1","title":"ok"},{"id":2},null,"x"]');
  assert.deepEqual(recentRead(storage), [{ id: 'n1', title: 'ok' }]);
  store.set(RECENT_KEY, 'not json');
  assert.deepEqual(recentRead(storage), []);
  const blocked = { getItem: () => { throw new Error('denied'); }, setItem: () => { throw new Error('denied'); } };
  assert.deepEqual(recentRead(blocked), []);
  assert.equal(recentWrite(blocked, list), false);
});

test('recent Nodes are the Nodes the page opened, wherever they were opened, not only those chosen in the box', (t) => {
  // What the page hands over: the Node of a details answer, and nothing for any other answer.
  const answer = { node: { ...label('n1'), lifecycle: 'approved', content: { rules: ['r'] } }, edges: [] };
  assert.equal(openedNode(answer, 'n1'), answer.node);
  assert.equal(openedNode(answer, 'n2'), null, 'the details still show an older Node: the read of n2 failed');
  assert.equal(openedNode({ broken: true, record: { id: 'n1' } }, 'n1'), null, 'a broken record is not a Node to come back to');
  assert.equal(openedNode({ node: { id: 'n1' } }, 'n1'), null, 'no title, no row to draw');
  assert.equal(openedNode(null, 'n1'), null);
  assert.equal(openedNode(answer, null), null);
  // remember() is what the page calls for a list pick, a map pick or an address: the box lists it and keeps it.
  const page = fakePage();
  t.after(page.close);
  const store = new Map();
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) };
  const heard = []; // what the page is told: the list as it is at each change (the Connections tab's start draws it too)
  const search = new SearchBox(page.input, page.box, { openNode: () => {}, storage, onRecent: () => heard.push(search.recent.map((item) => item.id).join(' ')) });
  search.useProject('/work/app');
  assert.deepEqual(heard, [''], 'the project\'s own list was read');
  for (let i = 1; i <= 9; i += 1) search.remember(openedNode({ node: { ...label(`n${i}`), content: {} } }, `n${i}`));
  assert.equal(heard.length, 10, 'every Node opened is told');
  assert.equal(heard[9], 'n9 n8 n7 n6 n5 n4 n3 n2');
  assert.equal(search.recent, search.view.recent, 'the list the page shows elsewhere is the box\'s own');
  search.remember(openedNode({ broken: true }, 'n3')); // nothing opened: the list stays as it is
  assert.deepEqual(search.view.recent.map((item) => item.id), ['n9', 'n8', 'n7', 'n6', 'n5', 'n4', 'n3', 'n2'], 'the last 8, newest first');
  assert.deepEqual(Object.keys(search.view.recent[0]), ['id', 'key', 'title', 'layer', 'type'], 'the label only, never the content');
  search.remember(label('n4')); // opened again (from the map, say): it moves to the front, once
  assert.deepEqual(search.view.recent.map((item) => item.id), ['n4', 'n9', 'n8', 'n7', 'n6', 'n5', 'n3', 'n2']);
  assert.deepEqual(recentRead(storage, recentKey('/work/app')), search.view.recent, 'kept for the next visit');
  assert.deepEqual(searchLines({ ...search.view, mode: 'recent' }, en.S).filter((line) => line.type === 'node').map((line) => line.node.id),
    search.view.recent.map((item) => item.id), 'an empty, focused box offers exactly these');
});

test('both languages define the search strings the box uses', () => {
  for (const table of [en.S, ko.S]) {
    for (const kind of ['node', 'file', 'section']) assert.equal(typeof table.search.kind[kind], 'string');
    for (const kind of ['change', 'edge']) assert.equal(typeof table.search.kind[kind], 'string');
    for (const field of ['key', 'title', 'summary', 'content', 'path', 'unit', 'heading', 'id', 'reason', 'approvedBy', 'note']) assert.equal(typeof table.search.fields[field], 'string');
    assert.match(table.search.operations(3), /3/);
    assert.match(table.search.openDocument('docs/a.md'), /docs\/a\.md/);
    for (const name of ['document', 'approver']) assert.equal(typeof table.search[name], 'string');
    assert.match(table.search.none('abc'), /abc/);
    assert.match(table.search.more(7), /7/);
    assert.match(table.search.loadMore(7), /7/);
    assert.equal(typeof table.search.failed, 'string');
    assert.equal(typeof table.retry, 'string', 'the row that asks again');
  }
});

// The least of a page the box touches: elements that record focus, blur and attributes. Rows are
// drawn into elements of the same kind (dom.mjs h() finds createElement here), so a test reads what
// the box offers from `search.items` and from the list's `hidden`, not from the drawn rows.
function fakePage() {
  const element = (extra = {}) => ({ attrs: {}, listeners: {}, dataset: {}, style: { setProperty() {} }, hidden: true, value: '', focused: 0, blurred: 0,
    isConnected: true,
    addEventListener(type, handler) { this.listeners[type] = handler; },
    setAttribute(name, value) { this.attrs[name] = value; }, append() {}, replaceChildren() {},
    classList: { on: {}, toggle(name, value) { this.on[name] = value; } }, querySelector: () => null, querySelectorAll: () => [], getClientRects: () => [{}],
    focus() { this.focused += 1; globalThis.document.activeElement = this; }, blur() { this.blurred += 1; }, select() {}, ...extra });
  const page = { input: element(), box: element(), elsewhere: element(), body: {} };
  globalThis.Node = class {};
  globalThis.document = { activeElement: page.elsewhere, body: page.body, listeners: {}, querySelector: () => null,
    createElement: () => element(), createTextNode: (text) => text,
    addEventListener(type, handler) { this.listeners[type] = handler; } };
  page.close = () => { delete globalThis.document; delete globalThis.Node; };
  return page;
}
const key = (name, extra = {}) => ({ key: name, prevented: false, preventDefault() { this.prevented = true; }, ...extra });

// A focused box whose requests the test answers by hand, in the order it likes.
function liveBox(t, options = {}) {
  const page = fakePage();
  t.after(page.close);
  const sent = [];
  const opened = [];
  const request = (path, { params }) => new Promise((resolve, reject) => { sent.push({ path, params, resolve, reject }); });
  const search = new SearchBox(page.input, page.box, { openNode: (item, { tab }) => opened.push([item.id, tab]), storage: null, request, ...options });
  search.run = () => search.fetch(); // no typing pause in a test
  document.activeElement = page.input;
  const turn = () => new Promise((resolve) => { setImmediate(resolve); });
  return { page, search, sent, opened,
    type(text) { page.input.value = text; page.input.listeners.input(); },
    press(name, extra) { const event = key(name, extra); page.input.listeners.keydown(event); return event; },
    async answer(index, groups) { sent[index].resolve({ result: { groups } }); await turn(); },
    async fail(index, error) { sent[index].reject(error); await turn(); } };
}

test('the box never drops the focus: a chosen Node gets it from the caller, Esc closes first and then gives it back', (t) => {
  const page = fakePage();
  t.after(page.close);
  const store = new Map();
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) };
  const opened = [];
  const search = new SearchBox(page.input, page.box, { openNode: (node, options) => opened.push([node.id, options.tab]), storage });
  // "/" pressed on another control brings the focus to the box; typed inside a field it stays text.
  const slash = key('/');
  document.listeners.keydown(slash);
  assert.equal(document.activeElement, page.input);
  assert.equal(slash.prevented, true);
  document.activeElement = { tagName: 'INPUT' };
  const typed = key('/');
  document.listeners.keydown(typed);
  assert.equal(typed.prevented, false);
  document.activeElement = page.input;
  // Esc with the list open: only the list closes.
  page.input.value = '입고';
  page.box.hidden = false;
  page.input.listeners.keydown(key('Escape'));
  assert.deepEqual([page.box.hidden, page.input.value, document.activeElement === page.input, page.input.attrs['aria-expanded']], [true, '입고', true, 'false']);
  // Esc again: the text goes and the focus returns to where "/" took it from, never to BODY by a blur.
  page.input.listeners.keydown(key('Escape'));
  assert.deepEqual([page.input.value, document.activeElement === page.elsewhere, page.elsewhere.focused, page.input.blurred], ['', true, 1, 0]);
  // Rows that answer an older text take neither a click nor Enter.
  document.activeElement = page.input;
  page.input.value = '반품';
  search.items = [{ type: 'node', node: label('old') }];
  search.active = 0;
  search.guard.want(requestKey('입고'));
  search.guard.arrive(requestKey('입고'));
  search.guard.want(requestKey('반품'));
  const click = { target: { closest: () => ({ dataset: { item: '0' } }) } };
  page.box.listeners.click(click);
  page.input.listeners.keydown(key('Enter'));
  assert.deepEqual(opened, [], 'the old row stays shut');
  assert.equal(search.guard.enter, true, 'Enter waits for the answer');
  // Fresh rows: choosing hands the Node (and its tab) to the caller without blurring the box.
  search.guard.want(requestKey('old'));
  search.guard.arrive(requestKey('old'));
  search.items = [{ type: 'node', node: label('a'), tab: 'code' }];
  page.box.hidden = false;
  page.box.listeners.click(click);
  assert.deepEqual(opened, [['a', 'code']]);
  assert.deepEqual([page.input.blurred, page.box.hidden], [0, true], 'the caller moves the focus to the details; the box does not blur');
  assert.deepEqual([search.view.recent, store.size], [[], 0], 'the page lists the Node once it has read it; the box does not on the click');
});

test('an Enter that waits for an answer goes when the viewer turns away: Esc, the list closing, the focus leaving', async (t) => {
  const { page, search, sent, opened, type, press, answer } = liveBox(t);
  type('출고');
  await answer(0, [group('node', [node('a')])]);
  assert.deepEqual([page.box.hidden, search.items.map((line) => line.node.id)], [false, ['a']]);
  // The text grows, Enter is pressed while the rows are dim, then Esc: the viewer gave up.
  type('출고 지시');
  press('Enter');
  assert.equal(search.guard.enter, true);
  assert.equal(press('Escape').prevented, true);
  assert.deepEqual([page.box.hidden, search.guard.enter, page.input.value], [true, false, '출고 지시']);
  await answer(1, [group('node', [node('b')])]);
  assert.deepEqual(opened, [], 'the late answer opens nothing');
  assert.equal(page.box.hidden, true, 'and the list Esc closed does not open by itself');
  // Enter brings the list back and chooses nothing; pressed on the rows it chooses.
  press('Enter');
  assert.deepEqual([page.box.hidden, opened], [false, []]);
  press('Enter');
  assert.deepEqual(opened, [['b', undefined]]);
  // Esc with no Enter, then the answer: shut until the viewer asks for the list (↓).
  page.input.listeners.focus(); // back in the box: the rows of the text it holds are shown again
  assert.equal(page.box.hidden, false);
  type('반품');
  press('Escape');
  await answer(2, [group('node', [node('c')])]);
  assert.equal(page.box.hidden, true);
  press('ArrowDown');
  assert.deepEqual([page.box.hidden, search.items.map((line) => line.node.id), sent.length], [false, ['c'], 3]);
  // The list closes for another reason (the focus left; the blur handler calls close()): the same.
  type('반품 접수');
  press('Enter');
  search.close();
  assert.equal(search.guard.enter, false);
  // The focus is on the map by the time the answer arrives: nothing is chosen there either.
  type('입고');
  press('Enter');
  document.activeElement = page.elsewhere;
  await answer(4, [group('node', [node('d')])]);
  assert.deepEqual([opened.length, page.box.hidden], [1, true]);
  // And the ordinary case still works: Enter while waiting, the viewer stays, the first row opens.
  document.activeElement = page.input;
  type('입고 검수');
  press('Enter');
  await answer(5, [group('node', [node('e'), node('f')])]);
  assert.deepEqual(opened[1], ['e', undefined]);
});

test('Enter pressed again on "N more" asks for nothing else and opens no Node; a held key chooses once', async (t) => {
  const { page, search, sent, opened, type, press, answer } = liveBox(t);
  type('출고');
  await answer(0, [group('node', [node('a')], { more: 17 })]);
  press('ArrowDown');
  assert.equal(search.items[search.active].type, 'more');
  press('Enter');
  assert.deepEqual([sent.length, sent[1].params.kind], [2, 'node']);
  press('Enter'); // a double press while the page of Nodes is on its way
  assert.equal(search.guard.enter, false, 'not taken as "choose what arrives"');
  await answer(1, [group('node', [node('x'), node('y')], { more: 15 })]);
  assert.deepEqual([opened, page.box.hidden, search.items.map((line) => line.type)], [[], false, ['back', 'node', 'node', 'page']]);
  press('Enter', { repeat: true }); // the key is still held down
  assert.deepEqual(opened, []);
  press('Enter');
  assert.deepEqual(opened, [['x', undefined]]);
  // Back to every group is the list's own request too.
  type('반품');
  await answer(2, [group('node', [node('a')], { more: 3 })]);
  press('ArrowDown');
  press('Enter');
  await answer(3, [group('node', [node('x')])]);
  search.all = null; // the grouped answer is not kept (the model was read again): "all results" asks
  search.active = 0;
  press('Enter');
  assert.equal(sent.length, 5);
  press('Enter');
  assert.equal(search.guard.enter, false);
  await answer(4, [group('node', [node('a')], { more: 3 })]);
  assert.equal(opened.length, 1);
});

test('after the page reads the model again the box asks again instead of drawing the rows of the older snapshot', async (t) => {
  const { page, search, sent, type, answer } = liveBox(t);
  search.invalidate(); // an empty box has nothing to ask
  assert.equal(sent.length, 0);
  type('입고');
  await answer(0, [group('node', [node('old')])]);
  // The viewer clicks outside, the model changes and is reloaded, the viewer comes back to the box.
  document.activeElement = page.elsewhere;
  search.close();
  search.invalidate();
  assert.deepEqual([search.guard.fresh, sent.length], [false, 1], 'nothing is asked while the list is shut');
  document.activeElement = page.input;
  page.input.listeners.focus();
  assert.equal(sent.length, 2, 'the same text is a new request');
  await answer(1, [group('node', [node('new')])]);
  assert.deepEqual(search.items.map((line) => line.node.id), ['new']);
  // With the list open the rows are asked for at once, and the old ones cannot be chosen meanwhile.
  search.invalidate();
  assert.deepEqual([search.guard.fresh, sent.length], [false, 3]);
  page.input.listeners.focus();
  assert.equal(sent.length, 4, 'without the refresh a returning focus would draw from memory');
});

test('recent Nodes belong to one project, and a Node that is gone leaves the list', (t) => {
  const page = fakePage();
  t.after(page.close);
  const store = new Map();
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) };
  const opened = [];
  // A list an earlier build kept for whatever project this address served then.
  recentWrite(storage, recentAdd([], label('unscoped')));
  assert.deepEqual([...store.keys()], [RECENT_KEY]);
  const first = new SearchBox(page.input, page.box, { openNode: (item) => opened.push(item.id), storage });
  assert.deepEqual(first.view.recent, [], 'nothing is read before the page knows its project');
  first.remember(label('early'));
  assert.equal(store.size, 1, 'and nothing is kept');
  first.useProject('/work/a');
  assert.deepEqual(first.view.recent, [], 'the project starts with its own list, not with another project\'s Nodes');
  first.remember(label('n1'));
  first.remember(label('n2'));
  assert.deepEqual([...store.keys()], [RECENT_KEY, recentKey('/work/a')]);
  assert.notEqual(recentKey('/work/a'), RECENT_KEY);
  // Another project served later on the same address starts with its own, empty list.
  const second = new SearchBox(page.input, page.box, { openNode: () => {}, storage });
  second.useProject('/work/b');
  assert.deepEqual(second.view.recent, []);
  second.remember(label('m1'));
  const again = new SearchBox(page.input, page.box, { openNode: () => {}, storage });
  again.useProject('/work/a');
  assert.deepEqual(again.view.recent.map((item) => item.id), ['n2', 'n1']);
  // Choosing a listed Node hands it to the page and changes nothing by itself: a Node that cannot be
  // read must not come back on top. The page then reports what it found.
  again.items = searchLines({ ...again.view, mode: 'recent' }, en.S).filter((line) => line.item);
  again.guard.want(requestKey(''));
  again.guard.arrive(requestKey(''));
  again.activate(1);
  assert.deepEqual([opened, again.view.recent.map((item) => item.id)], [[], ['n2', 'n1']]);
  again.forget('n1'); // NOT_FOUND
  assert.deepEqual(again.view.recent.map((item) => item.id), ['n2']);
  assert.deepEqual(recentRead(storage, recentKey('/work/a')).map((item) => item.id), ['n2']);
  again.forget('never-listed');
  assert.deepEqual(recentRead(storage, recentKey('/work/b')).map((item) => item.id), ['m1']);
  again.useProject(null); // no project: the list is the page's own
  assert.deepEqual(again.view.recent, []);
  again.remember(label('x'));
  for (const project of ['', 7, null]) {
    again.useProject(project);
    assert.deepEqual(again.view.recent.map((item) => item.id), ['x'], 'still no project: the page keeps what it has');
  }
  assert.equal(store.size, 3);
  assert.deepEqual(recentRead(storage).map((item) => item.id), ['unscoped'], 'the old list is left as it was');
});

test('a refresh names the same project again and keeps the recent Nodes, also when the storage cannot be used', (t) => {
  const page = fakePage();
  t.after(page.close);
  const blocked = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };
  for (const storage of [null, blocked]) {
    const search = new SearchBox(page.input, page.box, { openNode: () => {}, storage });
    search.useProject('/work/a');
    search.remember(label('n1'));
    search.useProject('/work/a'); // reloadAll() reads the project again
    assert.deepEqual(search.view.recent.map((item) => item.id), ['n1'], 'remembered for this page');
    search.useProject('/work/b');
    assert.deepEqual(search.view.recent, [], 'another project never shows them');
  }
  // With a working storage another tab may have opened Nodes meanwhile: the list on this page stands until it is loaded again.
  const store = new Map();
  const storage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value) };
  const search = new SearchBox(page.input, page.box, { openNode: () => {}, storage });
  search.useProject('/work/a');
  search.remember(label('n1'));
  recentWrite(storage, [label('other-tab')], recentKey('/work/a'));
  search.useProject('/work/a');
  assert.deepEqual(search.view.recent.map((item) => item.id), ['n1']);
});

test('a failed request ends the waiting: the list says so and asks again on Enter, on a click, or when the page says the server is back', async (t) => {
  const errors = [];
  const { page, search, sent, opened, type, press, answer, fail } = liveBox(t, { showError: (error) => errors.push(error.code) });
  const box = () => [page.box.attrs['aria-busy'], page.box.classList.on.stale, page.box.hidden];
  type('출고');
  assert.deepEqual(box(), ['true', true, true]);
  await fail(0, { code: 'NETWORK', message: 'Cannot reach the GUI server' });
  assert.deepEqual(errors, ['NETWORK']);
  assert.deepEqual(box(), ['false', false, false], 'nothing is on its way, and the list is there to say so');
  assert.deepEqual(search.items.map((line) => line.type), ['retry']);
  assert.equal(search.failure, 'NETWORK');
  // The page's status is OK again: the same text is asked without a key being pressed.
  assert.equal(search.retry(), true);
  assert.deepEqual([sent.length, sent[1].params.q, page.box.attrs['aria-busy'], search.failure], [2, '출고', 'true', null]);
  await answer(1, [group('node', [node('n1')])]);
  assert.deepEqual([search.items.map((line) => line.node.id), page.box.attrs['aria-busy']], [['n1'], 'false']);
  assert.deepEqual([search.retry(), sent.length], [false, 2], 'an answered text is not asked again');
  // Enter on the failed list asks again and chooses nothing, now or when the answer comes.
  type('출고 2');
  await fail(2, { code: 'INTERNAL', message: 'boom' });
  assert.deepEqual([search.failure, box()], ['INTERNAL', ['false', false, false]]);
  assert.equal(press('Enter').prevented, true);
  assert.deepEqual([sent.length, search.guard.enter, search.guard.failed], [4, false, null]);
  await fail(3, { code: 'INTERNAL', message: 'boom' });
  // A click on the "try again" row does the same (rows of an older text stay unclickable while waiting).
  page.box.listeners.click({ target: { closest: () => ({ dataset: { item: '0' } }) } });
  assert.equal(sent.length, 5);
  page.box.listeners.click({ target: { closest: () => ({ dataset: { item: '0' } }) } });
  assert.equal(sent.length, 5, 'asked once: while the answer is awaited a click does nothing');
  await answer(4, [group('node', [node('n2')])]);
  assert.deepEqual([search.items.map((line) => line.node.id), opened], [['n2'], []]);
  // A request of an older text that fails late is not this text's failure.
  type('반');
  type('반품');
  await fail(5, { code: 'TIMEOUT', message: 'late' });
  assert.deepEqual([search.guard.failed, page.box.attrs['aria-busy'], search.items.map((line) => line.type)], [null, 'true', ['node']]);
  // Without the focus the page's retry asks nothing; coming back to the box does.
  await fail(6, { code: 'NETWORK', message: 'down' });
  document.activeElement = page.elsewhere;
  assert.deepEqual([search.failure, search.retry(), sent.length], [null, false, 7]);
  document.activeElement = page.input;
  page.input.listeners.focus();
  assert.equal(sent.length, 8);
  await answer(7, [group('node', [node('n3')])]);
  assert.deepEqual(search.items.map((line) => line.node.id), ['n3']);
  // Esc shut the list before the failure: it stays shut, is not busy, and Enter asks again.
  type('입고');
  press('Escape');
  await fail(8, { code: 'NETWORK', message: 'down' });
  assert.deepEqual(box(), ['false', false, true]);
  press('Enter');
  assert.equal(sent.length, 10);
  await answer(9, [group('node', [node('n4')])]);
  assert.deepEqual([page.box.hidden, search.items.map((line) => line.node.id), opened], [false, ['n4'], []]);
});

test('the list scrolls down just far enough to show what is under an opened row, and never past the row', () => {
  // (scrolled to, height of the list, top of the row, end of its last line), in px of the list's content
  assert.equal(revealTop(0, 240, 100, 200), 0, 'in sight already: nothing moves');
  assert.equal(revealTop(90, 240, 300, 450), 210, 'the last line comes to the lower edge');
  assert.equal(revealTop(240, 90, 300, 450), 300, 'more lines than fit: the row goes to the top and stays in sight');
  assert.equal(revealTop(90, 240, 300, 330), 90, 'a row with nothing new below the edge');
  assert.equal(revealTop(400, 240, 300, 700), 400, 'never up');
});

// A search box on the stand-in DOM (tests/fake-dom.mjs), which lays nothing out: every line of the
// list is LINE px high, in the order drawn, and the list shows `clientHeight` px of them from `scrollTop`.
const LINE = 30;
function drawnBox(t, { height }) {
  const dom = installDom();
  t.after(dom.remove);
  const input = dom.el('input');
  const box = dom.el('ul');
  Object.assign(box, { hidden: true, clientHeight: height, clientTop: 1, scrollTop: 0 });
  const lines = () => box.children.flatMap((part) => part.children);
  const rect = (el) => {
    if (el === box) return { top: 99, bottom: 101 + height };
    const top = 100 + lines().indexOf(el) * LINE - box.scrollTop;
    return { top, bottom: top + LINE };
  };
  const sent = [];
  const opened = [];
  const search = new SearchBox(input, box, { openNode: (item, options) => opened.push([item.id, options]), openFile: (id) => opened.push([id, 'file']),
    openChange: (id) => opened.push([id, 'change']), openDocument: (id) => opened.push([id, 'doc']), storage: null, rect,
    request: (path, { params }) => new Promise((resolve) => { sent.push({ params, resolve }); }) });
  search.run = () => search.fetch(); // no typing pause in a test
  document.activeElement = input;
  return { input, box, search, sent, opened, lines,
    async type(text, groups) {
      input.value = text;
      await input.fire('input');
      sent[sent.length - 1].resolve({ result: { groups } });
      await settled();
    },
    press: (name) => input.fire('keydown', { key: name }) };
}

test('the box says whether the viewer went on in it after choosing a Node, so the page can leave the focus there', async (t) => {
  const { input, search, opened, type, press } = drawnBox(t, { height: 8 * LINE });
  assert.equal(search.inUse, false);
  await type('svc', [group('node', [node('n0'), node('n1')])]);
  assert.equal(search.inUse, true, 'typing is use');
  const choose = async () => { await press('ArrowDown'); await press('Enter'); await settled(); };
  await choose();
  assert.equal(opened.length, 1);
  assert.equal(search.inUse, false, 'a chosen Node starts it again: the keys that chose it do not count');
  // What the viewer may do in the box while the Node is read: new text, a key, or coming back to it.
  for (const [what, act] of [['text', () => input.fire('input')], ['a key', () => input.fire('keydown', { key: 'ArrowDown' })], ['the focus', () => input.fire('focus')]]) {
    search.inUse = false;
    await act();
    assert.equal(search.inUse, true, what);
  }
  search.inUse = false;
  await input.fire('keydown', { key: 'Enter', repeat: true });
  assert.equal(search.inUse, false, 'the key that chose the Node, still held down, is not use');
});

test('a section row opened near the end of the list brings its Nodes into sight; the row, the focus and the active row stay', async (t) => {
  // Lines: head, 8 Node rows, head, section a (line 10, item 8), section b. The list shows 8 lines.
  const { input, box, search, opened, lines, type, press } = drawnBox(t, { height: 8 * LINE });
  await type('svc', [group('node', Array.from({ length: 8 }, (_, i) => node(`n${i}`))),
    group('section', [sec('a', [label('x'), label('y'), label('z')], { nodeTotal: 5 }), sec('b', [label('w')])])]);
  assert.equal(lines().length, 12);
  for (let i = 0; i < 8; i += 1) await press('ArrowDown');
  assert.equal(search.active, 8);
  box.scrollTop = 3 * LINE; // where the browser has scrolled to: the active row (line 10) is the last in sight
  await press('Enter');
  // Under the row now: x, y, z and "2 more Nodes" (lines 11 to 14). 15 lines end at 450 px; 240 are shown.
  assert.equal(lines().length, 16);
  assert.equal(box.scrollTop, 15 * LINE - 8 * LINE, 'the note under the last Node is the last line in sight');
  assert.ok(10 * LINE >= box.scrollTop, 'the section row is still in sight');
  assert.equal(search.active, 8, 'the active row is the section row');
  assert.equal(input.getAttribute('aria-activedescendant'), 'so-8');
  assert.equal(document.activeElement, input, 'the focus stays in the box');
  assert.equal(lines()[10].getAttribute('aria-selected'), 'true');
  assert.deepEqual(opened, []);
  // Shut again: nothing to bring into sight, nothing moves.
  await press('Enter');
  assert.deepEqual([lines().length, box.scrollTop, search.active], [12, 7 * LINE, 8]);
  // A Node chosen under the section row opens on its Source tab.
  await press('Enter');
  await press('ArrowDown');
  await press('Enter');
  assert.deepEqual(opened, [['x', { tab: 'source' }]]);
});

test('a file row chosen opens the file\'s screen: the box closes and gives the pick to the page, which nothing opens in place', async (t) => {
  const { input, box, search, opened, lines, type, press } = drawnBox(t, { height: 8 * LINE });
  await type('cart', [group('file', [file('a_cart', [label('x'), label('y')], { nodeTotal: 2 }), file('a_lone', [])])]);
  const [row, bare] = lines().slice(1);
  assert.deepEqual([row.className, bare.className], ['sb-row file', 'sb-row file'], 'a file row is no toggle: no caret that opens, no leaf state');
  assert.equal(row.querySelector('.sb-caret').textContent, '›');
  assert.equal(row.getAttribute('aria-label'), [en.S.search.kind.file, 'src/a_cart.py', en.S.search.nodeCount(2)].join(' · '));
  assert.equal(bare.getAttribute('aria-label'), [en.S.search.kind.file, 'src/a_lone.py', en.S.search.noNode].join(' · '), 'a file bound to no Node opens as well');
  assert.equal(search.active, 0, 'the first row is the active one');
  await press('ArrowDown');
  await press('Enter');
  assert.deepEqual(opened, [['a_lone', 'file']]);
  assert.deepEqual([box.hidden, input.getAttribute('aria-expanded'), search.inUse], [true, 'false', false], 'the box closes; the keys that chose it are not use');
  assert.equal(lines().length, 3, 'nothing was opened under the row');
});

const longList = () => [group('node', Array.from({ length: 8 }, (_, i) => node(`n${i}`))),
  group('section', [sec('a', [label('x'), label('y'), label('z')], { nodeTotal: 5 }), sec('b', [label('w')])])];

test('an opened row with more Nodes than the list can show goes to the top of the list', async (t) => {
  const { box, type, press } = drawnBox(t, { height: 3 * LINE });
  await type('svc', longList());
  for (let i = 0; i < 8; i += 1) await press('ArrowDown');
  box.scrollTop = 8 * LINE; // line 10 is the last of the three in sight
  await press('Enter');
  assert.equal(box.scrollTop, 10 * LINE, 'the row is the first line in sight, two of its Nodes under it');
});

test('an opened row whose Nodes are in sight already moves nothing', async (t) => {
  const { box, lines, type, press } = drawnBox(t, { height: 20 * LINE });
  await type('svc', longList());
  for (let i = 0; i < 8; i += 1) await press('ArrowDown');
  await press('Enter');
  assert.deepEqual([lines().length, box.scrollTop], [16, 0]);
});

test('only the lines under the opened row count: the rows that follow them are not brought into sight', async (t) => {
  // Lines: head, section a, head, 8 Node rows. The list shows 3 lines; opened, a's one Node is the third.
  const { box, lines, type, press } = drawnBox(t, { height: 3 * LINE });
  await type('svc', [group('section', [sec('a', [label('x')])]), group('node', Array.from({ length: 8 }, (_, i) => node(`n${i}`)))]);
  await press('Enter');
  assert.deepEqual([lines().length, box.scrollTop], [12, 0]);
});

test('a section row of two Nodes follows the same rule, and its Nodes name no file', async (t) => {
  const section = { kind: 'section', id: 'sec_1', path: 'a.md', heading: 'H', nodes: [label('s1'), label('s2')], nodeTotal: 2, snippet: null };
  const { box, opened, type, press } = drawnBox(t, { height: 2 * LINE });
  await type('h', [group('section', [section])]);
  await press('Enter');
  assert.equal(box.scrollTop, LINE, 'head, row, two Nodes: the row and one Node are shown');
  await press('ArrowDown');
  await press('Enter');
  assert.deepEqual(opened, [['s1', { tab: 'source' }]]);
});

// --- the groups of stage P4: ChangeSets, Edges by their reason, and a section's document ------------------
// Rows as the server sends them: the samples of source-contract.json (held to the real route by tests/test_gui_source.py).
const SEARCH = (name) => sample('search', name).result.groups;
const groupOf = (groups, kind) => groups.find((found) => found.kind === kind);

test('lines: a ChangeSet and an Edge are one line each, which opens a screen; a section that names its document opens with the way to it first, then its Nodes', () => {
  assert.deepEqual(CONTRACT.values.searchKinds, ['node', 'file', 'section', 'change', 'edge'], 'the groups, in the server\'s order');
  const cited = SEARCH('search cited');
  assert.deepEqual(shape(searchLines(view({ groups: cited }), en.S)), ['head - node', 'node item node', 'head - edge', 'edge item edge']);
  const changes = SEARCH('search fixture');
  const lines = searchLines(view({ groups: changes }), en.S);
  assert.deepEqual(shape(lines), ['head - change', ...groupOf(changes, 'change').rows.map(() => 'change item change'), 'more item change']);
  assert.equal(lines[0].text, `${en.S.search.kind.change} ${groupOf(changes, 'change').total}`);
  const section = groupOf(SEARCH('search 담기'), 'section').rows[0];
  assert.ok(section.fileId, 'the sample names the document of the section');
  const groups = [group('section', [section])];
  assert.deepEqual(shape(searchLines(view({ groups }), en.S)), ['head - section', 'toggle item section']);
  const open = searchLines(view({ groups, expanded: new Set([rowKey(section)]) }), en.S);
  assert.deepEqual(shape(open), ['head - section', 'toggle item section', 'doc item section', 'node item section']);
  assert.deepEqual([open[2].row, open[2].child], [section, true]);
  // A section with no Node made from it still leads to its document: it opens, with that one line.
  const bare = { ...section, nodes: [], nodeTotal: 0 };
  assert.deepEqual(shape(searchLines(view({ groups: [group('section', [bare])], expanded: new Set([rowKey(bare)]) }), en.S)),
    ['head - section', 'toggle item section', 'doc item section']);
  // A section the answer names no document of (before stage P4) stays as it was: without Nodes, shut.
  const old = { ...bare, fileId: undefined };
  assert.deepEqual(shape(searchLines(view({ groups: [group('section', [old])], expanded: new Set([rowKey(old)]) }), en.S)), ['head - section', 'toggle item section']);
});

test('a ChangeSet row says its ID, status, time, trigger, approver and operations; a pick opens its screen and closes the box', async (t) => {
  const { input, box, search, opened, lines, type, press } = drawnBox(t, { height: 10 * LINE });
  const changes = SEARCH('search fixture');
  const rows = groupOf(changes, 'change').rows;
  await type('fixture', changes);
  const drawn = lines().filter((el) => el.className.startsWith('sb-row change'));
  const { total } = groupOf(changes, 'change');
  assert.equal(drawn.length, rows.length, 'as many ChangeSet rows as the answer has: 5 of them all, the rest behind "N more"');
  assert.equal(drawn.length, 5);
  assert.ok(total > 5);
  assert.equal(lines().at(-1).textContent, en.S.search.more(total - 5));
  const [first] = drawn;
  const row = rows[0];
  assert.equal(first.querySelector('.sb-key').textContent, row.id);
  assert.equal(first.getAttribute('aria-label'), [en.S.search.kind.change, row.id, en.S.focus.other.change.status[row.status], `${en.S.search.approver} ${row.approvedBy}`,
    en.S.search.operations(row.operations)].join(' · '));
  assert.equal(first.querySelector('.sb-field').textContent, en.S.search.fields.reason, 'where it matched, in words');
  assert.ok(first.querySelector('.sb-meta').textContent.includes(row.nodes.map((node) => node.key).join(', ')), 'the Nodes it names, by key');
  drawn.forEach((el, i) => assert.equal(el.querySelector('.sb-meta').textContent, [en.S.search.operations(rows[i].operations), ...(rows[i].nodes.length ? [rows[i].nodes.map((node) => node.key).join(', ')] : [])].join(' · '),
    'the visible line counts its operations as the server did'));
  assert.ok(rows.some((r) => r.operations > 0));
  assert.ok(first.querySelector('.sb-sub').textContent.includes(`${row.trigger.entity} ${row.trigger.targetId}`), 'its trigger');
  assert.equal(search.active, 0);
  await press('Enter');
  assert.deepEqual(opened, [[row.id, 'change']]);
  assert.deepEqual([box.hidden, input.getAttribute('aria-expanded'), search.inUse], [true, 'false', false]);
  // A note of the review matched: the row says so in words, and the ID it shows is not marked.
  const noted = groupOf(SEARCH('search 이 연결'), 'change').rows[0];
  assert.equal(noted.snippet.field, 'note');
  assert.equal(snippetInPlace(noted), false, 'a note is shown under the row');
  assert.equal(snippetInPlace({ ...noted, snippet: { field: 'id', text: noted.id, ranges: [[0, 3]] } }), true, 'an ID shown whole is marked in place');
  assert.equal(snippetInPlace({ ...noted, snippet: { field: 'approvedBy', text: noted.approvedBy, ranges: [[0, 3]] } }), true);
});

test('an Edge row says its two Nodes, its type and its status by ● or ◌ and in words, with its reason; a pick opens the Node it starts from', async (t) => {
  const { box, opened, lines, type, press } = drawnBox(t, { height: 10 * LINE });
  const cited = SEARCH('search cited');
  const row = groupOf(cited, 'edge').rows[0];
  const confirmed = { ...row, id: 'e_confirmed', status: 'confirmed' };
  await type('cited', [groupOf(cited, 'node'), { ...groupOf(cited, 'edge'), total: 2, rows: [row, confirmed] }]);
  const drawn = lines().filter((el) => el.className.startsWith('sb-row edge'));
  assert.equal(drawn.length, 2);
  for (const [el, item, mark] of [[drawn[0], row, '◌'], [drawn[1], confirmed, '●']]) {
    const status = en.S.edgeStatus[item.status];
    assert.equal(el.querySelector('.sb-bind').textContent, `${mark} ${status}`, 'a symbol and a word: no colour tells the status');
    assert.equal(el.getAttribute('aria-label'), [en.S.search.kind.edge, `${item.from.key} ${item.type} ${item.to.key}`, status].join(' · '));
    assert.ok(el.querySelector('.sb-title').textContent.includes(`${item.from.key} ${item.type} → ${item.to.key}`));
    assert.equal(el.querySelector('.sb-snip .sb-field').textContent, en.S.search.fields.reason);
    assert.equal(el.querySelectorAll('.dot').length, 2, 'each end by the colour of its layer');
  }
  assert.equal(snippetInPlace(row), false, 'the reason is shown under the row');
  await press('ArrowDown');
  await press('Enter');
  assert.deepEqual(opened, [[row.from.id, { tab: undefined }]], 'the Node the Edge starts from, with no tab: the page opens it with the entry of a search pick (Connections)');
  assert.equal(box.hidden, true);
});

test('a rejected Edge in the Edge group has its own mark and its word, in both languages: never ◌', async (t) => {
  // The sample is the real route's answer (kind=edge) for the reason of an Edge a ChangeSet rejected.
  const { lines, type } = drawnBox(t, { height: 10 * LINE });
  const groups = SEARCH('search 기대는 연결, edges');
  const row = groupOf(groups, 'edge').rows[0];
  assert.equal(row.status, 'rejected');
  await type('기대는 연결', groups);
  const drawn = lines().find((el) => el.className.startsWith('sb-row edge'));
  assert.equal(drawn.querySelector('.sb-bind').textContent, `✕ ${en.S.edgeStatus.rejected}`);
  assert.equal(drawn.getAttribute('aria-label'), [en.S.search.kind.edge, `${row.from.key} ${row.type} ${row.to.key}`, en.S.edgeStatus.rejected].join(' · '));
  for (const strings of [en.S, ko.S]) assert.deepEqual(Object.keys(strings.edgeStatus), ['confirmed', 'suggested', 'rejected'], 'one word for each status, in each language');
  assert.equal(ko.S.edgeStatus.rejected, '거절됨');
});

test('a section opened in place leads to its document: the first line under it opens document Focus', async (t) => {
  const { opened, lines, type, press } = drawnBox(t, { height: 10 * LINE });
  const groups = SEARCH('search 담기');
  const section = groupOf(groups, 'section').rows[0];
  await type('담기', groups);
  await press('Enter'); // the section row opens
  const doc = lines().find((el) => el.className === 'sb-row doc child');
  assert.ok(doc, 'the way to the document');
  assert.equal(doc.getAttribute('aria-label'), en.S.search.openDocument(section.path));
  assert.equal(doc.querySelector('.sb-path').textContent, section.path);
  assert.deepEqual(opened, []);
  await press('ArrowDown');
  await press('Enter');
  assert.deepEqual(opened, [[section.fileId, 'doc']]);
});

test('"N more" of the ChangeSets asks for that group alone, a page at a time, as the contract allows', async (t) => {
  const { search, sent, lines, input } = drawnBox(t, { height: 30 * LINE });
  input.value = 'fixture';
  await input.fire('input');
  sent[0].resolve({ result: { groups: SEARCH('search fixture') } });
  await settled();
  for (let i = 0; i < 5; i += 1) await input.fire('keydown', { key: 'ArrowDown' });
  await input.fire('keydown', { key: 'Enter' }); // "N more"
  assert.deepEqual(sent[1].params, { q: 'fixture', kind: 'change', limit: 20, offset: 0 });
  assert.deepEqual(requestFaults('/api/search', Object.fromEntries(Object.entries(sent[1].params).filter(([, value]) => value !== null))), []);
  sent[1].resolve({ result: { groups: SEARCH('search fixture, changes') } });
  await settled();
  assert.equal(lines().filter((el) => el.className.startsWith('sb-row change')).length, groupOf(SEARCH('search fixture'), 'change').total, 'every ChangeSet the group has, in one list');
  assert.equal(search.view.mode, 'kind');
  for (const kind of ['change', 'edge']) assert.deepEqual(requestFaults('/api/search', { q: 'x', kind, limit: 20, offset: 20 }), [], `kind=${kind} is a page of its own`);
});
