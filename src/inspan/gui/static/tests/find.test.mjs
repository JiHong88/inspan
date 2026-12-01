// Home and the lists of the Connections tab (find.mjs) on the stand-in DOM, against a server that answers
// as home-contract.json says and faults every request, value and field read the contract does not name.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { BINDINGS, CELLS, GLOBS, HomeScreen, KIND_ARGS, LAUNCHERS, OFFSET_MAX, PAGE, VALUES, cellNumbers, choicesOf, findAddress, findQuery, isFindAddress, matrixRows, matrixStep, pageRange, pagerOf,
  parseFindAddress, requestOf, scrollOfState, titleOfQuery } from '../find.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { addressOf, firstOfCenter, keyboardToCenter, writeTabEntry } from '../wiring.mjs';
import { flushFocus, installDom, settled } from './fake-dom.mjs';
import { fakeNav } from './focus-standin.mjs';
import { CONTRACT, errorSample, requestFaults, sample } from './home-contract.mjs';
import { EMPTY, HOME, L6_ONLY, NAMES, bigHome, like, mount } from './home-standin.mjs';
import * as lens from './lens-contract.mjs';
import * as source from './source-contract.mjs';

const { values } = CONTRACT;
const LENS = lens.CONTRACT.values; // the lists of the reach and what stage P3 made of the workflows
const OWN = LENS.kinds.filter((kind) => !values.kinds.includes(kind)); // the kinds lens-contract.json holds alone: reach
const SOURCE = source.CONTRACT.values; // the lists of the ledger and the history (stage P4)
const H = S.find.home;
const L = S.find.list;
const here = (name) => readFileSync(new URL(name, import.meta.url), 'utf8');
const texts = (els) => els.map((el) => el.textContent);
// What a sighted reader sees of an element: its text without the parts kept for assistive technology.
const seen = (el) => el.childNodes.map((node) => (node.childNodes ? (node.classList.contains('sr-only') ? '' : seen(node)) : node.textContent)).join('');
// Two elements are compared by identity and named in the message (assert.equal would print both trees).
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
// Every narrowing of a list of the ledger or the history: each argument given or not (a batch, a document
// and a Node by an ID of the samples); a pair the contract refuses (every with node) names no list.
const LEDGER_ARGS = { documents: { every: ['true'] }, batches: { state: SOURCE.batchStates, document: ['f_67de590179d9f40a'] },
  questions: { blocking: ['true', 'false'], batch: ['b_one'], document: ['f_67de590179d9f40a'] }, changes: { every: ['true'], node: ['n_3df18d232d975b4c96353a6a5c3cc767'] } };
const choices = (kind) => Object.entries(LEDGER_ARGS[kind]).reduce((queries, [name, list]) => queries.flatMap((query) => [query, ...list.map((value) => ({ ...query, [name]: value }))]), [{ kind }])
  .filter((query) => !(query.every && query.node));
const given = (query) => Object.fromEntries(Object.entries(query).filter(([, value]) => value !== null));
const samplesOf = () => values.kinds.flatMap((kind) => Object.entries(CONTRACT.routes[kind].samples).map(([name, answer]) => ({ kind, name, answer })));
const cellOf = (home, row, col) => home.result.matrix.cells.find((cell) => cell.row === row && cell.col === col);
const rowOf = (home, row) => home.result.matrix.rows.find((entry) => entry.key === row);
// The start of the Connections tab, read as a page without an address reads it.
const start = async (t, options) => {
  const page = mount(t, options);
  await page.read();
  return page;
};
// A list opened by its address, as a typed address or a link opens it.
const list = async (t, hash, options) => {
  const page = mount(t, { hash, ...options });
  await page.read();
  return page;
};
const td = (page, row, col) => page.all('tr.hm-row')[values.rows.indexOf(row)].querySelectorAll('td.hm-cell')[values.columns.indexOf(col)];
const total = (page) => page.findRoot.querySelector('.fl-total b').textContent;
const keysOf = (page) => texts(page.all('.fl-rows .key', page.findRoot));
// A key pressed on a control of Home: the listener of the matrix gets it as a browser hands it up.
const keyOn = (page, el, name, fields = {}) => page.home.body.fire('keydown', { key: name, target: el, altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, ...fields });
// The request a number of Home stands for, and the number itself, by the name of its control.
const wanted = (at) => {
  const [row, col, mark] = at.split('/');
  return row === 'broken' ? { kind: 'broken' } : col === 'head' ? { kind: 'nodes', row } : col === 'bar' ? { kind: 'nodes', row, mark } : { kind: 'nodes', row, col, mark };
};
const numberOf = (home, at) => {
  const [row, col, mark] = at.split('/');
  return row === 'broken' ? rowOf(home, row).records : col === 'head' ? rowOf(home, row).nodes : col === 'bar' ? rowOf(home, row).bar[mark] : cellOf(home, row, col)[mark];
};
// Every text a page holds: what is written, and every attribute and data value of every element.
const everything = (root) => {
  const parts = [root.textContent];
  const walk = (el) => {
    parts.push(el.className, ...Object.values(el.attributes).map(String), ...Object.values(el.dataset).map(String), ...Object.entries(el.style.props).map(([name, value]) => `${name}:${value}`));
    for (const child of el.children) walk(child);
  };
  walk(root);
  return parts.join('\n');
};

// --- the fixed lists and the addresses ----------------------------------------------------------------
test('the fixed lists of this module are the contract\'s: kinds, their arguments, the values, the page, the cells and the launchers', () => {
  assert.equal(PAGE, values.page);
  assert.equal(CELLS, values.cells);
  assert.equal(CELLS, values.rows.length * values.columns.length);
  assert.equal(LAUNCHERS, values.launchers.length);
  const names = ['rows', 'columns', 'layers', 'codeRelations', 'marks', 'expectations', 'codes', 'ruleJudgements', 'fileJudgements', 'gaps', 'items', 'itemArguments', 'breaks'];
  for (const name of names) assert.deepEqual(VALUES[name], values[name], name);
  const lensNames = ['dirs', 'reachMarks', 'breaks', 'layers'];
  for (const name of lensNames) assert.deepEqual(VALUES[name], LENS[name], `${name} of lens-contract.json`);
  assert.deepEqual(OWN, ['reach']);
  assert.deepEqual(VALUES.batchStates, SOURCE.batchStates, 'batchStates of source-contract.json');
  assert.deepEqual(VALUES.kinds, [...values.kinds, ...OWN, ...SOURCE.kinds], 'the kinds of the three contracts');
  // The values of `blocking` and `every` are the ones source-contract.json's checks take, and no other.
  for (const [kind, name] of [['questions', 'blocking'], ['documents', 'every'], ['changes', 'every']]) {
    for (const value of [...VALUES[name], 'yes', 'True', '1', 'false ']) {
      assert.equal(source.requestFaults('/api/find', { kind, [name]: value }).length === 0, VALUES[name].includes(value), `${kind} ${name}=${value}`);
    }
  }
  assert.deepEqual(Object.keys(VALUES).sort(), [...new Set(['kinds', ...names, ...lensNames, 'batchStates', 'blocking', 'every'])].sort(), 'an address is held to these lists and to no other');
  assert.deepEqual(Object.keys(KIND_ARGS), VALUES.kinds);
  for (const kind of VALUES.kinds) {
    const route = (OWN.includes(kind) ? lens.CONTRACT : SOURCE.kinds.includes(kind) ? source.CONTRACT : CONTRACT).routes[kind];
    assert.deepEqual(KIND_ARGS[kind], route.arguments.accepted.filter((name) => !['kind', 'offset', 'limit'].includes(name)), `${kind}: the arguments, in the contract's order`);
  }
  // The list of the workflows is one route in both contracts: home-contract.json has it as lens-contract.json does.
  assert.deepEqual(CONTRACT.routes.workflows, lens.CONTRACT.routes.workflows);
  assert.deepEqual(values.launchers.find((entry) => entry.key === 'workflows'), { key: 'workflows', opens: LENS.launcher.opens, ofOpens: LENS.launcher.ofOpens });
});

test('a list has one address: its kind, its arguments in the contract\'s order and the offset of a later page; read back it is the same list', () => {
  const reach = OWN.flatMap((kind) => Object.entries(lens.CONTRACT.routes[kind].samples).map(([name, answer]) => ({ kind, name, answer, faults: lens.requestFaults })));
  for (const { kind, name, answer, faults = requestFaults } of [...samplesOf(), ...reach]) {
    const { query, offset } = answer.result;
    if (offset % PAGE) continue; // a sample asked with a limit of its own (the cut page of the workflows, lens-contract.json): the page asks 50 rows from a multiple of 50
    const asked = findQuery({ kind, ...query, offset }); // an argument that is null was not given
    assert.deepEqual(asked, { kind, ...given(query), offset }, name);
    const address = findAddress(asked);
    assert.deepEqual(parseFindAddress(address), asked, address);
    assert.doesNotMatch(address, /limit/, 'the page size is never in an address');
    assert.deepEqual(requestOf(asked), { kind, ...given(query), ...(offset ? { offset } : {}), limit: PAGE }, 'the page always asks for 50 rows');
    assert.deepEqual(faults('/api/find', requestOf(asked)), [], `${address} asks for what the contract allows`);
    assert.equal(titleOfQuery(asked), answer.result.head.title, `${name}: the name the address gives the list is the server's`);
  }
  assert.equal(findAddress({ kind: 'reach', node: 'n_dom_order', dir: 'down', layer: 'L3', mark: 'files', offset: 0 }), '#find/reach?node=n_dom_order&dir=down&layer=L3&mark=files');
  assert.deepEqual(parseFindAddress('#find/reach?mark=breaks&dir=up&node=n_feat_cart&offset=50'), { kind: 'reach', node: 'n_feat_cart', dir: 'up', mark: 'breaks', offset: 50 });
  assert.equal(findAddress({ kind: 'workflows', breaks: 'some', offset: 0 }), '#find/workflows?breaks=some');
  // Every name lens-contract.json gives a list of the reach is the name of a list some address opens.
  const reaches = LENS.dirs.flatMap((dir) => [null, ...LENS.reachMarks].map((mark) => ({ kind: 'reach', node: 'n_dom_order', dir, ...(mark ? { mark } : {}) })));
  assert.deepEqual(reaches.map((query) => titleOfQuery(findQuery(query))), LENS.titles.filter((title) => title.startsWith('reach.')));
  for (const query of reaches) assert.deepEqual(lens.requestFaults('/api/find', requestOf(findQuery({ ...query, layer: 'L4' }))), [], findAddress(findQuery(query)));
  assert.equal(findAddress({ kind: 'nodes', row: 'L6', col: 'implements', mark: 'none', offset: 0 }), '#find/nodes?row=L6&col=implements&mark=none');
  assert.equal(findAddress({ kind: 'nodes', row: 'L6', col: 'implements', mark: 'none', offset: 50 }), '#find/nodes?row=L6&col=implements&mark=none&offset=50');
  assert.equal(findAddress({ kind: 'workflows', offset: 0 }), '#find/workflows');
  assert.equal(findAddress({ kind: 'broken', offset: 100 }), '#find/broken?offset=100');
  assert.equal(findAddress({ kind: 'ids', item: 'document', file: 'f_3b1c9d0e7a2f4c55', row: 'L1', offset: 0 }), '#find/ids?item=document&file=f_3b1c9d0e7a2f4c55&row=L1');
  assert.deepEqual(requestOf({ kind: 'nodes', row: 'L6', offset: 0 }), { kind: 'nodes', row: 'L6', limit: 50 });
  assert.deepEqual(requestOf({ kind: 'nodes', row: 'L6', offset: 100 }), { kind: 'nodes', row: 'L6', offset: 100, limit: 50 });
  // Arguments typed in another order name the same list, and its address is written in the contract's order.
  const typed = parseFindAddress('#find/nodes?mark=none&offset=50&col=implements&row=L6');
  assert.deepEqual(typed, { kind: 'nodes', row: 'L6', col: 'implements', mark: 'none', offset: 50 });
  assert.equal(findAddress(typed), '#find/nodes?row=L6&col=implements&mark=none&offset=50');
  assert.equal(findAddress(parseFindAddress('#find/nodes?offset=0')), '#find/nodes', 'the first page has no offset in its address');
  assert.deepEqual(parseFindAddress(`#find/broken?offset=${OFFSET_MAX}`), { kind: 'broken', offset: OFFSET_MAX });
  // Every name the contract gives a list is the name of a list some address opens.
  const every = [{ kind: 'nodes' }, { kind: 'nodes', row: 'L3' }, { kind: 'nodes', row: 'L3', mark: 'suggested' }, { kind: 'nodes', row: 'L3', col: 'L1', mark: 'confirmed' },
    { kind: 'features' }, { kind: 'features', code: 'confirmed' }, { kind: 'features', code: 'unconfirmed' }, { kind: 'rules' }, { kind: 'rules', judgement: 'deviates' },
    { kind: 'files', rule: 'n_rule' }, ...values.fileJudgements.map((judgement) => ({ kind: 'files', rule: 'n_rule', judgement })),
    { kind: 'gaps' }, ...values.gaps.map((gap) => ({ kind: 'gaps', gap })), { kind: 'workflows' }, ...values.breaks.map((breaks) => ({ kind: 'workflows', breaks })),
    { kind: 'suggested' }, { kind: 'suggested', row: 'L1' }, { kind: 'suggested', row: 'L1', col: 'L0' }, { kind: 'broken' },
    ...values.items.map((item) => ({ kind: 'ids', item, ...(item === 'document' ? { file: 'f_abc' } : {}), ...(item === 'change' ? { change: 'cs_1' } : {}) }))];
  assert.deepEqual(every.map((query) => titleOfQuery(findQuery(query))), values.titles);
  for (const query of every) assert.deepEqual(requestFaults('/api/find', requestOf(findQuery(query))), [], findAddress(findQuery(query)));
});

const REFUSED = [
  '#find', '#find/', '#find?kind=nodes', '#find/nodes?', '#find/nodes/', '#find/Nodes', '#find/nodes ', '#find/ nodes', '#find/node', '#find/suggested_edges', '#find/__proto__', '#find/constructor',
  '#find/nodes?row=L7', '#find/nodes?row=l6', '#find/nodes?row=L6 ', '#find/nodes?row= L6', '#find/nodes?row=L%36', '#find/nodes?row=L6%20', '#find/nodes?row=broken', '#find/nodes?row=',
  '#find/nodes?row', '#find/nodes?=L6', '#find/nodes?row=L6&', '#find/nodes?&row=L6', '#find/nodes?row=L6&&mark=none', '#find/nodes?row=L6&row=L5', '#find/nodes?row=L6&row=L6',
  '#find/nodes?col=L2', '#find/nodes?col=L2&mark=confirmed', '#find/nodes?mark=confirmed', '#find/nodes?row=L6&col=L2', '#find/nodes?row=L6&col=L9&mark=confirmed',
  '#find/nodes?row=L6&col=broken&mark=confirmed', '#find/nodes?row=L6&mark=bogus', '#find/nodes?row=L6&mark=Confirmed', '#find/nodes?row=L6&col=L2&mark=none',
  '#find/nodes?row=L6&col=follows&mark=none', '#find/nodes?row=L6&col=deviates&mark=none', '#find/nodes?row=L6&col=consumes&mark=none', '#find/nodes?row=L6&limit=50',
  '#find/nodes?row=L6&code=confirmed', '#find/nodes?row=L6&x=1', '#find/nodes?__proto__=L6', '#find/nodes?constructor=x', '#find/nodes?toString=x', '#find/nodes?kind=features',
  '#find/nodes?row=L6#x', '#find/nodes?row=L6?mark=none', '#find/nodes?row=L6;mark=none', '#find/nodes?row=L6,L5', '#find/nodes?row[]=L6',
  '#find/nodes?offset=25', '#find/nodes?offset=1', '#find/nodes?offset=-50', '#find/nodes?offset=50.0', '#find/nodes?offset=5e1', '#find/nodes?offset=050', '#find/nodes?offset=+50',
  '#find/nodes?offset=0x32', '#find/nodes?offset= 50', '#find/nodes?offset=', '#find/nodes?offset=fifty', '#find/nodes?offset=50&offset=100', `#find/nodes?offset=${OFFSET_MAX + 50}`,
  '#find/nodes?offset=99999999950', '#find/nodes?offset=100000000000000000000', '#find/nodes?offset=Infinity', '#find/nodes?offset=NaN',
  '#find/features?code=all', '#find/features?code=', '#find/features?row=L6', '#find/features?code=confirmed&code=unconfirmed', '#find/rules?judgement=follows', '#find/rules?judgement=outside',
  '#find/files', '#find/files?judgement=deviates', '#find/files?rule=ab', `#find/files?rule=${'n'.repeat(81)}`, '#find/files?rule=n_a b', '#find/files?rule=n_a%20b', '#find/files?rule=n_rule/../x',
  '#find/files?rule=n.rule', '#find/files?rule=n_rule&judgement=judged', '#find/files?rule=n_rule&judgement=inScope', '#find/files?rule=n_rule&row=L5', '#find/files?rule=<b>x</b>',
  '#find/files?rule=n_rule\u0000', '#find/files?rule=규칙규칙', '#find/gaps?gap=none', '#find/gaps?gap=suggestedOnly', '#find/workflows?row=L1', '#find/workflows?x',
  '#find/suggested?col=L0', '#find/suggested?row=L1&mark=suggested', '#find/suggested?row=L8', '#find/broken?offset=x', '#find/broken?row=L1',
  '#find/ids', '#find/ids?item=nothing', '#find/ids?item=document', '#find/ids?item=document&row=L1', '#find/ids?item=document&file=ab', '#find/ids?item=document&file=a/b/c',
  '#find/ids?item=document&file=f_abc&change=cs_1', '#find/ids?item=document&file=f_abc&row=L9', '#find/ids?item=change', '#find/ids?item=change&change=c', '#find/ids?item=change&change=cs.1',
  '#find/ids?item=change&change=cs_1&row=L1', '#find/ids?item=change&change=cs_1&file=f_abc', '#find/ids?item=noTests&file=f_abc', '#find/ids?item=noTests&row=L1', '#find/ids?item=noTests&change=cs_1',
  '#find/ids?file=f_abc', '#find/ids?item=noTests&item=noRun',
  '#find/workflows?breaks=all', '#find/workflows?breaks=', '#find/workflows?breaks=Some', '#find/workflows?breaks=some&breaks=none', '#find/workflows?breaks=some&dir=down',
  '#find/reach', '#find/reach?node=n_dom_order', '#find/reach?dir=down', '#find/reach?node=n_dom_order&dir=sideways', '#find/reach?node=n_dom_order&dir=Down',
  '#find/reach?node=ab&dir=down', '#find/reach?node=n_a b&dir=down', '#find/reach?node=n_dom_order/../x&dir=down', `#find/reach?node=${'n'.repeat(81)}&dir=down`,
  '#find/reach?node=n_dom_order&dir=down&layer=L7', '#find/reach?node=n_dom_order&dir=down&layer=broken', '#find/reach?node=n_dom_order&dir=down&mark=none',
  '#find/reach?node=n_dom_order&dir=down&mark=all', '#find/reach?node=n_dom_order&dir=down&row=L3', '#find/reach?node=n_dom_order&dir=down&col=L3',
  '#find/reach?node=n_dom_order&dir=down&breaks=some', '#find/reach?node=n_dom_order&dir=down&dir=up', '#find/reach?node=n_dom_order&dir=down&offset=10',
  '#find/reach?node=n_dom_order&dir=down&limit=50', '#find/reach?node=n_dom_order&dir=down&reach=down.n_a.n_b',
];

test('an address that does not name a list is refused part by part: a kind, an argument, a value, a pair or an offset the contract does not have', () => {
  for (const hash of REFUSED) assert.equal(parseFindAddress(hash), null, hash);
  for (const hash of ['', '#', '#focus', '#finder/nodes', '#findings', 'find/nodes', '#FIND/nodes', '#/find/nodes', ' #find/nodes', null, undefined, 7, {}]) assert.equal(parseFindAddress(hash), null, String(hash));
  // What is not text of an address is refused as well (a list a part of the page asks for by its arguments).
  for (const query of [null, undefined, 'nodes', 7, [], {}, { kind: 'Nodes' }, { kind: 'nodes', row: 6 }, { kind: 'nodes', row: ['L6'] }, { kind: 'nodes', row: { toString: () => 'L6' } },
    { kind: 'nodes', row: 'L6', offset: '50' }, { kind: 'nodes', offset: 1.5 }, { kind: 'nodes', offset: -50 }, { kind: 'nodes', offset: NaN }, { kind: 'nodes', offset: Infinity },
    { kind: 'nodes', offset: OFFSET_MAX + 50 }, { kind: 'nodes', offset: 20 }, { kind: 'nodes', limit: 10 }, { kind: 'nodes', constructor: 'x' }, { kind: 'workflows', row: 'L1' },
    { kind: 'files' }, { kind: 'files', rule: 'n_rule', judgement: true }, { kind: 'ids' }, { kind: 'ids', item: 'document' }]) assert.equal(findQuery(query), null, JSON.stringify(query));
  assert.deepEqual(findQuery({ kind: 'nodes', row: 'L6', col: null, mark: undefined }), { kind: 'nodes', row: 'L6', offset: 0 }, 'an argument that is null or missing is not given');
  // An ID is held to the pattern the server holds it to: the two agree on every text here.
  const ids = ['ab', 'abc', 'n_rule_api', 'N-1_x', 'a'.repeat(80), 'a'.repeat(81), 'n rule', 'n/rule', 'n.rule', '..', '...', 'f_3b1c9d0e7a2f4c55', 'docs.md', 'a%20b', 'n_규칙', '', '<x>'];
  for (const id of ids) {
    for (const [hash, params] of [[`#find/files?rule=${id}`, { kind: 'files', rule: id, limit: 50 }], [`#find/ids?item=document&file=${id}`, { kind: 'ids', item: 'document', file: id, limit: 50 }],
      [`#find/ids?item=change&change=${id}`, { kind: 'ids', item: 'change', change: id, limit: 50 }]]) {
      assert.equal(parseFindAddress(hash) !== null, requestFaults('/api/find', params).length === 0, hash);
    }
  }
  // Which addresses are a list's at all: the page hands those to the list screen, which says what they name.
  for (const hash of ['#find', '#find/', '#find/nodes', '#find/nodes?row=L6', '#find?x=1']) {
    assert.equal(isFindAddress(hash), true, hash);
    assert.deepEqual(addressOf(hash), { view: 'focus', center: 'find' }, `${hash}: the Connections tab, with a list as its centre`);
  }
  for (const hash of ['', '#focus', '#finder', '#findings/x', '#overview', '#review/find', 'find/nodes', null, undefined]) assert.equal(isFindAddress(hash), false, String(hash));
  assert.deepEqual(addressOf('#finder/nodes'), { view: 'focus', center: 'focus', parts: [] }, 'an address that names no tab is the start, as before');
});

test('no request is made from an address that was not checked: the screen says "no such list" and offers the way to the start', async (t) => {
  const page = await list(t, REFUSED[0]);
  for (const hash of REFUSED) {
    await page.open(hash);
    assert.equal(page.title().textContent, L.none, hash);
    assert.equal(page.findRoot.querySelector('.fl-lead').textContent, L.noneLead);
    assert.equal(page.act('home', page.findRoot).length, 1, 'the way to the start');
    assert.equal(page.rows().length, 0);
    assert.equal(page.nav.read(), hash, 'the address stays as it was typed');
  }
  assert.deepEqual(page.srv.asked, [], 'the server was asked for nothing: neither a list nor Home, which is not on screen');
  assert.equal(page.live(), L.none, 'a screen reader hears it');
  assert.equal(page.calls.center, 'find', 'the Connections tab stays the open one, with the list screen as its centre');
  // The way to the start: Home, under its own history entry.
  await page.press(page.act('home', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#focus');
  assert.equal(page.calls.center, 'focus');
  assert.equal(page.srv.homes(), 1, 'and Home is read now that it is shown');
  assert.equal(page.all('td.hm-cell').length, CELLS);
  // A list a part of the page asks for with arguments that do not hold is "no such list" too, with no request.
  page.show('find');
  page.find.open({ kind: 'nodes', row: 'L6', col: 'L2' });
  await settled();
  assert.equal(page.title().textContent, L.none);
  assert.equal(page.srv.finds().length, 0);
  page.done();
});

// --- what an answer says (pure) -----------------------------------------------------------------------
test('the matrix is drawn row by row from the cells of the answer, 8 rows of 12 at most, and a cell shows the numbers that are counted there', () => {
  for (const home of [HOME, EMPTY, L6_ONLY, bigHome()]) {
    const rows = matrixRows(home.result.matrix);
    assert.deepEqual(rows.map(({ row }) => row.key), values.rows);
    for (const { row, cells } of rows) assert.deepEqual(cells.map((cell) => [cell.row, cell.col]), values.columns.map((col) => [row.key, col]), row.key);
    assert.equal(rows.reduce((n, { cells }) => n + cells.length, 0), CELLS);
  }
  // An answer that carried more is not drawn further; one that carried less is drawn as far as it goes.
  const more = structuredClone(HOME.result.matrix);
  more.rows.push({ key: 'L7', nodes: 1, bar: { confirmed: 1, suggested: 0, none: 0, rest: 0 }, records: null });
  more.columns.push('extra');
  more.cells = more.rows.flatMap((row) => more.columns.map((col) => ({ row: row.key, col, confirmed: 1, suggested: 1, none: 1, review: null })));
  assert.equal(more.cells.length, 9 * 13);
  const drawn = matrixRows(more);
  assert.equal(drawn.length, 8);
  assert.ok(drawn.every(({ row, cells }) => cells.length === 12 && cells.every((cell, at) => cell.row === row.key && cell.col === values.columns[at])), 'each row keeps its own cells');
  const less = structuredClone(HOME.result.matrix);
  less.cells.length = 30;
  assert.equal(matrixRows(less).reduce((n, { cells }) => n + cells.length, 0), 30);
  // A number that is null is not counted there; 0 is a count.
  assert.deepEqual(cellNumbers({ confirmed: 15, suggested: 7, none: 5 }), [{ mark: 'confirmed', n: 15 }, { mark: 'suggested', n: 7 }, { mark: 'none', n: 5 }]);
  assert.deepEqual(cellNumbers({ confirmed: 2, suggested: 0, none: null }), [{ mark: 'confirmed', n: 2 }, { mark: 'suggested', n: 0 }]);
  assert.deepEqual(cellNumbers({ confirmed: 0, suggested: 0, none: 0 }).map(({ n }) => n), [0, 0, 0]);
  assert.deepEqual(cellNumbers({ confirmed: null, suggested: null, none: null }), [], 'a neutral cell');
});

test('the arrow keys walk the numbers of a row, go to the nearest row that has a number in the same place, and Home and End go to the ends', () => {
  // Three rows: a head and two cells each. The second row has no number in its first cell; the third has none in its head.
  const grid = [[['a/head', 'a/bar'], ['a/1/c', 'a/1/s'], ['a/2/c']], [['b/head'], [], ['b/2/c', 'b/2/s', 'b/2/review']], [[], ['c/1/c'], []]];
  const step = (name, key, ctrl) => matrixStep(grid, name, key, ctrl);
  assert.equal(step('a/head', 'ArrowRight'), 'a/bar');
  assert.equal(step('a/bar', 'ArrowRight'), 'a/1/c', 'from the head into the cells');
  assert.equal(step('a/2/c', 'ArrowRight'), null, 'the end of the row: nowhere to go');
  assert.equal(step('a/1/c', 'ArrowLeft'), 'a/bar');
  assert.equal(step('a/head', 'ArrowLeft'), null);
  assert.equal(step('b/head', 'ArrowRight'), 'b/2/c', 'an empty cell is passed over');
  assert.equal(step('a/head', 'ArrowDown'), 'b/head');
  assert.equal(step('a/bar', 'ArrowDown'), 'b/head', 'the row below has fewer numbers in that place: its last');
  assert.equal(step('a/1/s', 'ArrowDown'), 'c/1/c', 'the row below has no number there: the next row that has');
  assert.equal(step('a/2/c', 'ArrowDown'), 'b/2/c');
  assert.equal(step('b/2/review', 'ArrowDown'), null);
  assert.equal(step('c/1/c', 'ArrowUp'), 'a/1/c');
  assert.equal(step('b/2/review', 'ArrowUp'), 'a/2/c');
  assert.equal(step('a/head', 'ArrowUp'), null);
  assert.equal(step('b/2/s', 'Home'), 'b/head');
  assert.equal(step('b/head', 'End'), 'b/2/review');
  assert.equal(step('b/2/s', 'Home', true), 'a/head', 'with Ctrl: the first number of the matrix');
  assert.equal(step('a/head', 'End', true), 'c/1/c', 'and the last');
  assert.equal(step('a/head', 'Enter'), null);
  assert.equal(step('nowhere', 'ArrowRight'), null);
  assert.equal(matrixStep([], 'a', 'ArrowDown'), null);
});

test('a page says which rows of how many it holds and where its pager goes; a kind offers the choices of its one argument with a fixed list', () => {
  const rows = (n) => Array.from({ length: n }, (_, at) => ({ id: `n_${at}` }));
  assert.deepEqual(pageRange({ rows: rows(50), offset: 50, total: 171 }), { rows: rows(50), from: 51, to: 100, total: 171, past: false });
  assert.deepEqual(pageRange({ rows: rows(21), offset: 150, total: 171 }), { rows: rows(21), from: 151, to: 171, total: 171, past: false });
  assert.deepEqual(pageRange({ rows: [], offset: 0, total: 0 }), { rows: [], from: 0, to: 0, total: 0, past: false }, 'an empty list');
  assert.deepEqual(pageRange({ rows: [], offset: 200, total: 171 }), { rows: [], from: 0, to: 0, total: 171, past: true }, 'an offset past the end');
  assert.equal(pageRange({ rows: rows(80), offset: 0, total: 80 }).rows.length, PAGE, 'never more than a page, whatever the answer carries');
  assert.equal(pageRange({ rows: rows(80), offset: 0, total: 80 }).to, 50);
  assert.deepEqual(pagerOf({ offset: 0, total: 171 }), { first: null, prev: null, next: 50 });
  assert.deepEqual(pagerOf({ offset: 50, total: 171 }), { first: 0, prev: 0, next: 100 });
  assert.deepEqual(pagerOf({ offset: 150, total: 171 }), { first: 0, prev: 100, next: null });
  assert.deepEqual(pagerOf({ offset: 0, total: 50 }), { first: null, prev: null, next: null }, 'one page');
  assert.deepEqual(pagerOf({ offset: 0, total: 51 }), { first: null, prev: null, next: 50 });
  assert.deepEqual(pagerOf({ offset: 200, total: 171 }), { first: 0, prev: 150, next: null });
  // The choices: every value of the contract's list, and "all" first; each is a list of its own.
  const picks = (query) => { const found = choicesOf(findQuery(query)); return found ? found.choices.map((choice) => [choice.value, choice.on, findAddress(findQuery(choice.query))]) : null; };
  assert.deepEqual(picks({ kind: 'features', code: 'unconfirmed' }), [[null, false, '#find/features'], ['unconfirmed', true, '#find/features?code=unconfirmed'], ['confirmed', false, '#find/features?code=confirmed']]);
  assert.deepEqual(picks({ kind: 'gaps' }).map(([value, on]) => [value, on]), [[null, true], ...values.gaps.map((gap) => [gap, false])]);
  assert.deepEqual(picks({ kind: 'rules', judgement: 'deviates' }), [[null, false, '#find/rules'], ['deviates', true, '#find/rules?judgement=deviates']]);
  assert.deepEqual(picks({ kind: 'files', rule: 'n_rule', judgement: 'mixed', offset: 50 }).map(([value, on, address]) => [value, on, address]),
    [[null, false, '#find/files?rule=n_rule'], ...values.fileJudgements.map((judgement) => [judgement, judgement === 'mixed', `#find/files?rule=n_rule&judgement=${judgement}`])],
    'the files of the same rule, from their first page');
  assert.deepEqual(picks({ kind: 'nodes', row: 'L3' }).map(([value, on]) => [value, on]), [[null, false], ...values.layers.map((layer) => [layer, layer === 'L3'])]);
  assert.deepEqual(picks({ kind: 'nodes' })[0], [null, true, '#find/nodes']);
  assert.deepEqual(picks({ kind: 'workflows' }), [[null, true, '#find/workflows'], ['some', false, '#find/workflows?breaks=some'], ['none', false, '#find/workflows?breaks=none']]);
  assert.deepEqual(picks({ kind: 'reach', node: 'n_dom_order', dir: 'up', layer: 'L3', mark: 'files', offset: 50 }), [[null, false, '#find/reach?node=n_dom_order&dir=up&layer=L3'],
    ...LENS.reachMarks.map((mark) => [mark, mark === 'files', `#find/reach?node=n_dom_order&dir=up&layer=L3&mark=${mark}`])], 'the same Node, direction and layer, from the first page');
  for (const query of [{ kind: 'nodes', row: 'L3', mark: 'none' }, { kind: 'nodes', row: 'L3', col: 'L1', mark: 'confirmed' }, { kind: 'suggested' }, { kind: 'suggested', row: 'L1' },
    { kind: 'broken' }, { kind: 'ids', item: 'noTests' }]) assert.equal(picks(query), null, JSON.stringify(query));
  // The scroll an entry of the history keeps for its list.
  assert.equal(scrollOfState({ find: { scroll: 240 } }), 240);
  for (const state of [null, undefined, 7, 'x', {}, { find: null }, { find: {} }, { find: { scroll: -4 } }, { find: { scroll: '240' } }, { find: { scroll: NaN } }, { focus: { trail: [] } }]) {
    assert.equal(scrollOfState(state), 0, JSON.stringify(state));
  }
});

test('every name the server gives a list, every reason a row is in one and every value of a choice has words in both languages', () => {
  for (const [lang, strings] of [['en', EN], ['ko', KO]]) {
    const F = strings.find;
    // The names of the lists of the ledger and the history: source-contract.json's, and the ones of every
    // narrowing of the batches and the questions (gui_source.list_title).
    const ledger = [...SOURCE.titles, ...['batches', 'questions'].flatMap((kind) => choices(kind).map((query) => titleOfQuery(findQuery(query))))];
    const titles = [...values.titles, ...LENS.titles.filter((name) => !values.titles.includes(name)), ...new Set(ledger)];
    assert.deepEqual(LENS.titles.filter((name) => name.startsWith('workflows.')), values.titles.filter((name) => name.startsWith('workflows.')), 'the workflows have one set of names');
    assert.deepEqual(Object.keys(F.list.title).sort(), [...titles].sort(), `${lang}: the titles are the contracts', name for name`);
    for (const name of titles) assert.ok(typeof F.list.title[name] === 'string' && F.list.title[name].trim() && F.list.title[name] !== name, `${lang} ${name}`);
    assert.deepEqual(Object.keys(F.list.why).sort(), [...new Set([...values.whyKinds, ...Object.values(SOURCE.whyKinds).flat()])].sort(), `${lang}: the reasons are the contracts'`);
    assert.deepEqual(LENS.whyKinds.workflows.filter((kind) => !values.whyKinds.includes(kind)), [], 'the reasons of a workflow row are words of the lists');
    // The reasons of a row of the reach: how far and by what (reach), what the break lacks (break), the Nodes a file is bound to (bound).
    assert.deepEqual(LENS.whyKinds.reach, ['reach', 'break', 'bound']);
    assert.deepEqual(Object.keys(F.list.reachWhy), ['via', 'viaFrom', 'bound']);
    assert.deepEqual(Object.keys(F.list.choice.workflows), LENS.breaks);
    assert.deepEqual(Object.keys(F.list.choice.reach), LENS.reachMarks);
    assert.deepEqual(Object.keys(F.list.reachMark), LENS.reachMarks);
    assert.deepEqual(Object.keys(F.list.reachWord), LENS.reachMarks);
    assert.deepEqual(Object.keys(F.list.subject.reach), LENS.dirs);
    for (const kind of values.whyKinds) assert.ok(['string', 'function', 'object'].includes(typeof F.list.why[kind]) && F.list.why[kind], `${lang} ${kind}`);
    assert.deepEqual(Object.keys(F.launch.name), values.launchers.map((entry) => entry.key), `${lang}: the launchers`);
    assert.deepEqual(Object.keys(F.launch.hint), values.launchers.map((entry) => entry.key));
    // the launcher of the document sections counts three states; its hint names each in the word the card it opens uses for it
    for (const state of ['pending', 'batched', 'deferred']) {
      const word = strings.ov.bulk.docBar({ [state]: 1 }).replace(/ 1$/, '');
      assert.ok(word && F.launch.hint.documents.toLowerCase().includes(word.toLowerCase()), `${lang}: the hint of the document sections names "${word}"`);
    }
    assert.deepEqual(Object.keys(F.launch.whole), values.launchers.filter((entry) => entry.ofOpens || entry.key === 'documents').map((entry) => entry.key), `${lang}: the whole a number is a part of`);
    assert.deepEqual(Object.keys(F.launch.unknown), values.unknown, `${lang}: why a launcher has no number`);
    assert.deepEqual(Object.keys(F.list.choice.features).sort(), [...values.codes].sort());
    assert.deepEqual(Object.keys(F.list.choice.gaps), values.gaps);
    assert.deepEqual(Object.keys(F.list.choice.rules), values.ruleJudgements);
    assert.deepEqual(Object.keys(F.list.choice.files), values.fileJudgements);
    assert.deepEqual(Object.keys(F.list.judgement), values.judgements, `${lang}: the judgement of a file row`);
    assert.deepEqual(Object.keys(F.list.ruleStatus), values.ruleStatuses);
    assert.deepEqual(Object.keys(F.list.gone), ['NOT_FOUND', 'BROKEN_RECORD', 'UNKNOWN_CHANGESET']);
    for (const mark of values.marks) assert.ok(F.home.cellMark[mark] && F.home.barMark[mark], `${lang} ${mark}`);
  }
  // The entry of a cell and the name of a number: the row, the column and what is counted.
  assert.equal(EN.find.home.review(3), 'Review 3 suggested ›');
  assert.equal(KO.find.home.review(3), '제안 3개 검토 ›');
  assert.equal(EN.find.home.cellName('L6', 'implements', 15, EN.find.home.cellMark.confirmed), 'L6, implements: 15 Nodes confirmed');
  assert.equal(EN.find.home.cellName('L6', 'implements', 1, EN.find.home.cellMark.none), 'L6, implements: 1 Node with none');
  assert.match(KO.find.home.cellName('L6', 'implements', 15, KO.find.home.cellMark.confirmed), /^L6, implements: .*15/);
  assert.match(EN.find.home.reviewName('L2', 'L1', 3, 2), /L2, L1.*3 suggested Edges.*2 related_to Edges/);
  assert.doesNotMatch(EN.find.home.reviewName('L2', 'L1', 3, 0), /related_to/);
  assert.match(KO.find.home.reviewName('L2', 'L1', 3, 2), /related_to Edge 2/);
  assert.doesNotMatch(KO.find.home.reviewName('L2', 'L1', 3, 0), /related_to/);
});

// --- Home -----------------------------------------------------------------------------------------------
// The first sample with an example in its row L6: 27 Nodes, and implements `15 · ◌7 · —5`.
function planHome() {
  const home = structuredClone(HOME);
  Object.assign(rowOf(home, 'L6'), { nodes: 27, bar: { confirmed: 20, suggested: 4, none: 2, rest: 1 } });
  Object.assign(cellOf(home, 'L6', 'implements'), { confirmed: 15, suggested: 7, none: 5 });
  Object.assign(cellOf(home, 'L6', 'verifies'), { confirmed: 0, suggested: 0, none: 27 });
  return home;
}

for (const [name, home] of [['a model with code, rules and broken records', HOME], ['an empty model', EMPTY], ['a project that expects code of L6 only', L6_ONLY], ['a layer of 171 Nodes', bigHome()]]) {
  test(`Home draws exactly 96 cells and 7 launchers, as a table that names its rows and columns: ${name}`, async (t) => {
    const page = await start(t, { home });
    const { matrix, launchers } = home.result;
    const table = page.all('table.hm-matrix');
    assert.equal(table.length, 1);
    assert.equal(page.all('td.hm-cell').length, CELLS);
    assert.equal(page.all('tr.hm-row').length, values.rows.length);
    for (const row of page.all('tr.hm-row')) assert.equal(row.querySelectorAll('td.hm-cell').length, values.columns.length);
    assert.equal(page.all('li.hm-launch').length, LAUNCHERS);
    assert.deepEqual(page.all('li.hm-launch').map((li) => li.dataset.key), launchers.map((entry) => entry.key), 'the launchers stand in the answer\'s order');
    // A real table: a caption, a head for every column and every row, the two groups of columns named.
    assert.equal(table[0].querySelector('caption').textContent, H.caption);
    assert.deepEqual(texts(page.all('thead th.hm-col')), values.columns.map((col) => (values.layers.includes(col) ? col : S.focus.relation[col])));
    assert.equal(page.all('thead th[scope=col]').length, values.columns.length + 1, 'the 12 columns and the corner');
    assert.deepEqual(page.all('thead th[scope=colgroup]').map((th) => [th.textContent, th.getAttribute('colspan')]), [[H.groupLayers, '7'], [H.groupCode, '5']]);
    // Each name is an element of its own, which a narrow centre keeps in view: at the start of its columns
    // and beside the row heads while they scroll past, not centred over a span wider than the box.
    assert.deepEqual(page.all('thead th[scope=colgroup] > .hm-gname').map((el) => el.textContent), [H.groupLayers, H.groupCode]);
    const narrow = here('../app.css').slice(here('../app.css').indexOf('@container (max-width: 719px)'));
    assert.ok(narrow.includes('.hm-matrix thead .hm-colgroup { text-align: left; }') && narrow.includes('.hm-gname { display: inline-block; position: sticky; left: 130px; }'));
    assert.ok(narrow.includes('.hm-corner, .hm-rowhead { width: 124px; min-width: 124px; }'), 'the name stands clear of the row heads, which are 124 px wide there');
    assert.deepEqual(page.all('tbody th.hm-rowhead').map((th) => th.getAttribute('scope')), values.rows.map(() => 'row'));
    assert.deepEqual(page.all('tr.hm-row')[0].querySelectorAll('td.hm-cell').map((cell) => cell.dataset.col), texts(page.all('thead th.hm-col')), 'each cell carries the name of its column');
    // The numbers: one control for every number above 0, plain text for every 0, nothing for null.
    const numbers = matrix.cells.flatMap((cell) => values.marks.map((mark) => cell[mark]));
    const pressed = page.act('hm-num').filter((el) => el.closest('td') && !el.dataset.at.endsWith('/review'));
    assert.equal(pressed.length, numbers.filter((n) => n > 0).length);
    assert.equal(page.all('td.hm-cell .hm-n.zero').length, numbers.filter((n) => n === 0).length, '0 is a count: it is drawn');
    assert.equal(page.all('td.hm-cell .hm-n').length, numbers.filter((n) => n !== null).length, 'a number that is null is not drawn');
    const neutral = page.all('td.hm-cell.neutral');
    assert.equal(neutral.length, matrix.cells.filter((cell) => values.marks.every((mark) => cell[mark] === null)).length);
    assert.ok(neutral.every((cell) => cell.textContent === '' && cell.children.length === 0), 'a neutral cell holds nothing');
    assert.equal(page.all('tr.hm-row')[7].querySelectorAll('td.hm-cell.neutral').length, 12, 'the row of broken records has 12 neutral cells');
    assert.equal(page.act('hm-num').filter((el) => el.dataset.at.endsWith('/review')).length, matrix.cells.filter((cell) => cell.review).length);
    // What is said near the matrix, once: what the symbols mean, where Core expects code, what the layer columns leave out.
    const legend = page.focusRoot.querySelector('.hm-legend').textContent;
    assert.ok(legend.includes(H.legend) && legend.includes(H.keys));
    assert.ok(legend.includes(H.expects(matrix.expects.implements.join(', '), matrix.expects.verifies.join(', '))), 'the layers Core expects code of are the answer\'s');
    assert.ok(legend.includes(H.excluded('related_to')), 'layer columns do not count related_to: said in words');
    assert.equal(page.all('.hm-unread').length, matrix.unreadableFiles > 0 ? 1 : 0);
    if (matrix.unreadableFiles > 0) assert.equal(page.all('.hm-unread')[0].textContent, H.unreadable(matrix.unreadableFiles));
    assert.equal(page.srv.homes(), 1);
    assert.equal(page.srv.finds().length, 0, 'Home is drawn from /api/home alone');
    page.done();
  });
}

test('an answer that carries more than the caps is not drawn further: 96 cells in 8 rows of 12, and 7 launchers', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const within = dom.el('div');
  dom.document.body.append(within);
  const more = structuredClone(HOME);
  const { matrix } = more.result;
  matrix.rows.push({ key: 'L7', nodes: 4, bar: { confirmed: 4, suggested: 0, none: 0, rest: 0 }, records: null });
  matrix.columns.push('extra');
  matrix.cells = matrix.rows.flatMap((row) => matrix.columns.map((col) => cellOf(HOME, row.key, col) || { row: row.key, col, confirmed: 9, suggested: 9, none: 9, review: null }));
  more.result.launchers.push({ ...more.result.launchers[0], key: 'eighth' }, { ...more.result.launchers[0], key: 'ninth' });
  assert.equal(matrix.cells.length, 9 * 13);
  let asked = 0;
  const home = new HomeScreen({ request: async () => { asked += 1; return more; }, within, layerNames: () => NAMES });
  within.append(home.element());
  await settled();
  assert.equal(asked, 1);
  assert.equal(within.querySelectorAll('td.hm-cell').length, CELLS);
  assert.equal(within.querySelectorAll('tr.hm-row').length, 8);
  assert.equal(within.querySelectorAll('thead th.hm-col').length, 12);
  assert.equal(within.querySelectorAll('li.hm-launch').length, LAUNCHERS);
  assert.deepEqual(within.querySelectorAll('tr.hm-row').map((row) => row.querySelectorAll('td.hm-cell').length), Array(8).fill(12));
  assert.ok(!/extra|eighth|ninth|L7/.test(everything(within)), 'what lies beyond the caps is not on the page');
});

test('a cell writes its numbers as "15 · ◌7 · —5"; a number that is null is not drawn, 0 is drawn as text, and nothing on the page that shows 0 can be pressed', async (t) => {
  const home = planHome();
  const page = await start(t, { home });
  assert.equal(seen(td(page, 'L6', 'implements')), '15 · ◌7 · —5', 'confirmed, suggested only, none: as the plan writes a cell');
  assert.equal(seen(td(page, 'L6', 'verifies')), '0 · ◌0 · —27');
  assert.deepEqual(td(page, 'L6', 'verifies').querySelectorAll('button').map((el) => el.dataset.at), ['L6/verifies/none'], 'the two zeros are text');
  const zero = td(page, 'L6', 'verifies').querySelector('.hm-n.zero');
  assert.equal(zero.localName, 'span');
  assert.equal(zero.getAttribute('title'), H.cellName('L6', S.focus.relation.verifies, 0, H.cellMark.confirmed), 'a 0 still says what it counts');
  assert.equal(zero.querySelector('.sr-only').textContent, zero.getAttribute('title'));
  // A layer cell has no "none" number: nothing is written for it, not even a dash.
  const cell = cellOf(home, 'L1', 'L0');
  assert.deepEqual([cell.confirmed, cell.suggested, cell.none], [2, 0, null]);
  assert.equal(seen(td(page, 'L1', 'L0').querySelector('.hm-nums')), '2 · ◌0');
  assert.doesNotMatch(td(page, 'L1', 'L0').textContent, /—/);
  // The one rule for 0, on the whole page: the matrix, the bars, the row heads, the launchers.
  for (const el of [...page.act('hm-num'), ...page.act('hm-launch')]) assert.doesNotMatch(el.textContent, /^[●◌—]?0$/, `${el.dataset.at} is pressed for a list of nothing`);
  const zeros = [...page.all('.hm-n.zero'), ...page.all('.hm-ln.zero')];
  assert.ok(zeros.length > 100 && zeros.every((el) => el.localName === 'span' && el.querySelectorAll('button').length === 0 && el.dataset.act === undefined));
  page.done();
});

test('an empty model is drawn as zeros that open nothing: every number of Home is on the page and none is a control', async (t) => {
  const page = await start(t, { home: EMPTY });
  assert.equal(page.all('td.hm-cell').length, CELLS);
  assert.equal(page.focusRoot.querySelectorAll('.hm-body button').length, 0, 'no number of an empty model opens a list');
  assert.equal(seen(td(page, 'L6', 'implements')), '0 · ◌0 · —0');
  assert.equal(seen(td(page, 'L2', 'L1')), '0 · ◌0');
  assert.equal(seen(td(page, 'L0', 'implements')), '0 · ◌0', 'Core expects no code of L0: the cell has no third number');
  assert.deepEqual(page.all('li.hm-launch').map((li) => (li.querySelector('.hm-lnums') ? seen(li.querySelector('.hm-lnums')) : li.querySelector('.hm-unknown').textContent)),
    ['0 / 0', '0 / 0', '0', '0 / 0', S.find.launch.unknown.no_ledger, '0', '0']);
  assert.equal(page.all('.hm-bar .hm-seg').length, 0, 'a bar of nothing has no part');
  page.done();
});

test('every number that can be pressed is named by its row, its column and what is counted', async (t) => {
  const home = planHome();
  const page = await start(t, { home });
  const name = (at) => page.at('hm-num', at).getAttribute('aria-label');
  assert.equal(name('L6/implements/confirmed'), 'L6, implements: 15 Nodes confirmed');
  assert.equal(name('L6/implements/suggested'), 'L6, implements: 7 Nodes suggested only');
  assert.equal(name('L6/implements/none'), 'L6, implements: 5 Nodes with none');
  assert.equal(name('L6/head/nodes'), 'L6: 27 Nodes');
  assert.equal(name('L6/bar/confirmed'), 'L6: 20 Nodes with a confirmed connection');
  assert.equal(name('L6/bar/suggested'), 'L6: 4 Nodes with suggested connections only');
  assert.equal(name('L6/bar/none'), 'L6: 2 Nodes that no Edge touches');
  assert.equal(name('L1/bar/none'), 'L1: 1 Node that no Edge touches');
  assert.equal(name('broken/head/records'), 'Broken records: 2');
  for (const el of page.act('hm-num')) {
    const { at } = el.dataset;
    const [row, col] = at.split('/');
    const label = el.getAttribute('aria-label');
    assert.equal(el.getAttribute('title'), label, `${at}: the pointer reads the same name`);
    assert.ok(label.startsWith(row === 'broken' ? H.broken : values.columns.includes(col) ? `${row}, ${col}: ` : `${row}: `), `${at}: ${label}`);
    if (!at.endsWith('/review')) assert.ok(label.includes(String(numberOf(home, at))), `${at}: ${label}`);
  }
  assert.equal(page.at('hm-launch', 'features').getAttribute('aria-label'), `${S.find.launch.name.features}: 5`);
  assert.equal(page.at('hm-launch', 'features/of').getAttribute('aria-label'), `${S.find.launch.whole.features}: 10`);
  assert.ok(page.act('hm-launch').every((el) => el.getAttribute('aria-label') && el.getAttribute('title') === el.getAttribute('aria-label')));
  page.done();
});

test('every number of Home opens the list the contract names for it, and that list has as many rows as the number says', async (t) => {
  const page = await start(t);
  const numbers = page.act('hm-num').filter((el) => !el.dataset.at.endsWith('/review'));
  assert.ok(numbers.length > 80, `${numbers.length} numbers`);
  for (const el of numbers) {
    const { at } = el.dataset;
    const n = numberOf(HOME, at);
    assert.equal(el.textContent.replace(/^[●◌—]/, ''), String(n), `${at}: the number on the page is the answer's`);
    await page.press(el);
    assert.deepEqual(page.srv.last(), { path: '/api/find', params: { ...wanted(at), limit: PAGE } }, at);
    assert.equal(page.nav.read(), findAddress(findQuery(wanted(at))), at);
    assert.equal(page.calls.center, 'find');
    assert.equal(total(page), at.startsWith('broken') ? L.total.records(n) : L.total.nodes(n), `${at}: the list's total is the number that was pressed`);
    assert.equal(page.rows().length, Math.min(n, PAGE), at);
    await page.back();
    assert.equal(page.calls.center, 'focus');
  }
  assert.equal(page.srv.finds().length, numbers.length, 'one request a list');
  assert.equal(page.srv.homes(), 1, 'coming back to Home asks for nothing');
  page.done();
});

test('the request a number makes is the one the contract\'s sample of that list has, and a launcher opens what the contract says it opens', async (t) => {
  const home = structuredClone(HOME);
  rowOf(home, 'L1').bar = { confirmed: 3, suggested: 1, none: 1, rest: 0 }; // the sample of a bar's part is L1, suggested only
  const page = await start(t, { home });
  const cases = [['nodes', 'the Nodes of one layer', 'hm-num', 'L1/head/nodes'], ['nodes', 'a part of a row\'s bar', 'hm-num', 'L1/bar/suggested'], ['nodes', 'the Nodes of a layer cell', 'hm-num', 'L6/L2/confirmed'],
    ['nodes', 'the Nodes of a code cell', 'hm-num', 'L6/implements/confirmed'], ['nodes', 'the Nodes a cell expects code of and has none', 'hm-num', 'L6/verifies/none'],
    ['features', 'the features without confirmed code', 'hm-launch', 'features'], ['features', 'every feature', 'hm-launch', 'features/of'],
    ['rules', 'the rules a file deviates from', 'hm-launch', 'rules'], ['rules', 'every rule', 'hm-launch', 'rules/of'], ['gaps', 'every Node with a gap', 'hm-launch', 'gaps'],
    ['workflows', 'the workflows with a break', 'hm-launch', 'workflows'], ['workflows', 'the workflows', 'hm-launch', 'workflows/of'], ['broken', 'the broken records', 'hm-launch', 'broken'], ['broken', 'the broken records', 'hm-num', 'broken/head/records']];
  for (const [route, name, act, at] of cases) {
    const { kind, query, offset } = sample(route, name).result;
    assert.equal(offset, 0);
    await page.press(page.at(act, at));
    assert.deepEqual(page.srv.last().params, { kind, ...given(query), limit: PAGE }, `${at}: ${name}`);
    await page.back();
  }
  // The launchers of the contract, one by one: `number` opens `opens`, `of` opens `ofOpens` (from stage P4 the
  // launchers documents and changes open the lists of source-contract.json).
  for (const entry of values.launchers) {
    await page.press(page.at('hm-launch', entry.key));
    assert.deepEqual(page.srv.last().params, { ...entry.opens, limit: PAGE }, entry.key);
    assert.equal(page.nav.read(), findAddress(findQuery(entry.opens)));
    await page.back();
    if (!entry.ofOpens) {
      assert.equal(page.at('hm-launch', `${entry.key}/of`), undefined);
      continue;
    }
    await page.press(page.at('hm-launch', `${entry.key}/of`));
    assert.deepEqual(page.srv.last().params, { ...entry.ofOpens, limit: PAGE }, `${entry.key}/of`);
    await page.back();
  }
  page.done();
});

test('the head of a row shows the layer, its Nodes and the bar of four numbers; the parts are told apart by pattern, and "other" opens nothing and says what it is', async (t) => {
  const page = await start(t);
  const head = (row) => page.all('th.hm-rowhead')[values.rows.indexOf(row)];
  const l3 = head('L3');
  assert.deepEqual(rowOf(HOME, 'L3').bar, { confirmed: 6, suggested: 1, none: 1, rest: 1 });
  assert.equal(seen(l3.querySelector('.hm-rowname')), `L3${NAMES.L3}9`, 'the layer, its name and its Nodes');
  const bar = l3.querySelector('.hm-bar');
  assert.equal(bar.getAttribute('aria-hidden'), 'true', 'the numbers beside it say the same in words');
  assert.deepEqual(bar.children.map((part) => [part.className, part.style.props['--n']]), [['hm-seg solid', '6'], ['hm-seg dotted', '1'], ['hm-seg open', '1'], ['hm-seg hatch', '1']]);
  assert.equal(seen(l3.querySelector('.hm-barnums')), `●6 ◌1 —1 ${H.rest(1)}`);
  assert.deepEqual(l3.querySelectorAll('.hm-barnums button').map((el) => el.dataset.at), ['L3/bar/confirmed', 'L3/bar/suggested', 'L3/bar/none']);
  const rest = l3.querySelector('.hm-rest');
  assert.equal(rest.localName, 'span');
  assert.equal(rest.dataset.act, undefined, 'the fourth number is no control');
  assert.equal(rest.getAttribute('title'), H.restTitle, 'and says in words which Nodes it counts');
  assert.equal(rest.querySelector('.sr-only').textContent, H.restName('L3', 1));
  assert.equal(page.all('tr.hm-row')[3].style.props['--lc'], 'var(--layer-3)', 'the colour of a row is its layer\'s');
  // A part that counts nothing is not drawn, and its number is text.
  const l0 = head('L0');
  assert.deepEqual(l0.querySelector('.hm-bar').children.map((part) => part.className), ['hm-seg solid']);
  assert.equal(seen(l0.querySelector('.hm-barnums')), `●3 ◌0 —0 ${H.rest(0)}`);
  assert.deepEqual(l0.querySelectorAll('.hm-barnums button').map((el) => el.dataset.at), ['L0/bar/confirmed']);
  // The row of broken records: its count, no bar, no layer colour.
  const broken = head('broken');
  assert.equal(seen(broken), `${H.broken}2`);
  assert.equal(broken.querySelector('.hm-bar'), null);
  assert.equal(page.all('tr.hm-row')[7].style.props['--lc'], undefined);
  // The three first numbers open their lists.
  for (const [mark, n] of [['confirmed', 6], ['suggested', 1], ['none', 1]]) {
    await page.press(page.at('hm-num', `L3/bar/${mark}`));
    assert.deepEqual(page.srv.last().params, { kind: 'nodes', row: 'L3', mark, limit: PAGE });
    assert.equal(total(page), L.total.nodes(n));
    await page.back();
  }
  page.done();
});

test('a layer cell whose answer has a review entry shows "Review K suggested ›" with the K and the address of the answer; no other cell has one', async (t) => {
  const home = structuredClone(HOME);
  const reviewed = home.result.matrix.cells.filter((cell) => cell.review);
  reviewed[0].review.related = 0;
  assert.ok(reviewed.length > 1 && reviewed[1].review.related > 0);
  const page = await start(t, { home });
  const entries = page.act('hm-num').filter((el) => el.dataset.at.endsWith('/review'));
  assert.deepEqual(entries.map((el) => el.dataset.at), reviewed.map((cell) => `${cell.row}/${cell.col}/review`));
  assert.equal(page.all('.hm-review').length, reviewed.length, 'no entry where the answer has none');
  for (const [at, cell] of reviewed.entries()) {
    const el = entries[at];
    assert.equal(el.textContent, H.review(cell.review.suggested), 'K is the number of suggested Edges the answer gives');
    assert.equal(el.getAttribute('aria-label'), H.reviewName(cell.row, cell.col, cell.review.suggested, cell.review.related));
    assert.equal(el.getAttribute('title'), el.getAttribute('aria-label'));
    same(el.closest('td'), td(page, cell.row, cell.col), 'the entry stands in its own cell');
    assert.equal(el.closest('.hm-nums'), null, 'apart from the cell\'s numbers, which count Nodes');
    await page.press(el);
    assert.equal(page.calls.review.at(-1), cell.review.address, 'the address is the answer\'s');
  }
  assert.equal(page.calls.review.length, reviewed.length);
  assert.doesNotMatch(entries[0].getAttribute('title'), /related_to/);
  assert.match(entries[1].getAttribute('title'), new RegExp(`${reviewed[1].review.related} related_to`), 'the queue also lists that many related_to Edges: said in the entry\'s title');
  assert.equal(td(page, 'L6', 'implements').querySelectorAll('.hm-review').length, 0, 'a code cell has no review entry');
  assert.equal(page.srv.finds().length, 0, 'the entry opens the Review tab, not a list');
  assert.equal(page.calls.center, 'focus');
  page.done();
});

test('the seven launchers show their words and numbers, "N / M" where the answer gives the whole; documents and changes open their lists, whose totals are those numbers', async (t) => {
  const page = await start(t);
  const items = page.all('li.hm-launch');
  assert.deepEqual(items.map((li) => li.querySelector('.hm-lname').textContent), values.launchers.map((entry) => S.find.launch.name[entry.key]));
  assert.deepEqual(items.map((li) => seen(li.querySelector('.hm-lnums'))), ['5 / 10', '1 / 4', '11', '2 / 5', '14 / 120', '37', '2']);
  assert.equal(page.focusRoot.querySelector('.hm-launchers h4').textContent, S.find.launch.title);
  // Documents: its number opens the documents with an open section, its whole every document; changes opens the
  // ChangeSet records (source-contract.json `launchers`). Each list counts what the number counted.
  assert.deepEqual(items[4].querySelectorAll('button').map((el) => el.dataset.at), ['documents', 'documents/of']);
  assert.deepEqual(items[5].querySelectorAll('button').map((el) => el.dataset.at), ['changes']);
  const launcher = (key) => HOME.result.launchers.find((entry) => entry.key === key);
  for (const [at, opens, number] of [['documents', SOURCE.launchers.documents.opens, launcher('documents').number], ['documents/of', SOURCE.launchers.documents.ofOpens, launcher('documents').of],
    ['changes', SOURCE.launchers.changes.opens, launcher('changes').number]]) {
    await page.press(page.at('hm-launch', at));
    assert.deepEqual(page.srv.last().params, { ...opens, limit: PAGE }, at);
    assert.equal(page.nav.read(), findAddress(findQuery(opens)), at);
    assert.equal(total(page), L.total[at === 'changes' ? 'changesets' : 'documents'](number), `${at}: the list counts what the launcher counted`);
    await page.back();
    same(page.dom.document.activeElement, page.focusRoot.querySelector('[data-act=title]'), `${at}: Back from the list gives the keyboard to the heading of the start`);
  }
  page.done();
});

for (const [home, why] of [[EMPTY, 'no_ledger'], [L6_ONLY, 'ledger_unreadable']]) {
  test(`a launcher the server could not count says why in words and opens nothing: ${why}`, async (t) => {
    const page = await start(t, { home });
    const docs = page.all('li.hm-launch')[4];
    assert.equal(docs.dataset.key, 'documents');
    assert.equal(docs.querySelector('.hm-unknown').textContent, S.find.launch.unknown[why]);
    assert.equal(docs.querySelector('.hm-lnums'), null, 'no number, not a 0');
    assert.equal(docs.querySelectorAll('button').length, 0);
    assert.equal(docs.querySelector('.hm-lname').textContent, S.find.launch.name.documents);
    page.done();
  });
}

test('a launcher that names no list of the page (a card of the Overview, as before stage P4), or a reason it has no words for, opens nothing', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const within = dom.el('div');
  dom.document.body.append(within);
  const odd = structuredClone(HOME);
  Object.assign(odd.result.launchers[4], { opens: { overview: 'elsewhere' }, ofOpens: null });
  Object.assign(odd.result.launchers[5], { number: null, unknown: 'something_new' });
  const opened = [];
  const home = new HomeScreen({ request: async () => odd, within, layerNames: () => NAMES, openList: (query) => opened.push(query) });
  within.append(home.element());
  await settled();
  const items = within.querySelectorAll('li.hm-launch');
  assert.equal(items[4].querySelectorAll('button').length, 0);
  assert.equal(seen(items[4].querySelector('.hm-lnums')), '14 / 120');
  assert.equal(items[5].querySelector('.hm-unknown').textContent, S.find.launch.unknownOther);
  assert.deepEqual(opened, []);
});

test('the matrix is one stop of the Tab key and the arrow keys move between its numbers; the launchers are ordinary buttons', async (t) => {
  const page = await start(t);
  const nums = () => page.act('hm-num');
  const stops = () => nums().filter((el) => el.getAttribute('tabindex') === '0').map((el) => el.dataset.at);
  const active = () => page.dom.document.activeElement;
  const order = (row) => page.act('hm-num', page.all('tr.hm-row')[values.rows.indexOf(row)]).map((el) => el.dataset.at);
  assert.deepEqual(stops(), ['L0/head/nodes'], 'one stop: the first number');
  assert.ok(nums().every((el) => ['0', '-1'].includes(el.getAttribute('tabindex'))), 'every other number is reached by the arrows');
  assert.ok(page.act('hm-launch').every((el) => el.getAttribute('tabindex') === null));
  page.at('hm-num', 'L0/head/nodes').focus();
  let event = await keyOn(page, active(), 'ArrowRight');
  assert.equal(event.defaultPrevented, true, 'the key is the matrix\'s: the page does not scroll under it');
  assert.equal(active().dataset.at, order('L0')[1]);
  assert.deepEqual(stops(), [order('L0')[1]], 'the stop goes along');
  // Where the matrix scrolls in its box, the number the keyboard went to is brought whole into view there.
  assert.deepEqual([active().scrolledTo, active().scrolledIn.options], [1, { block: 'nearest', inline: 'nearest' }]);
  await keyOn(page, active(), 'End');
  assert.equal(active().dataset.at, order('L0').at(-1));
  assert.equal(active().scrolledTo, 1, 'after every key that moves the keyboard');
  event = await keyOn(page, active(), 'ArrowRight');
  assert.equal(active().dataset.at, order('L0').at(-1), 'the end of the row: the keyboard stays');
  assert.equal(event.defaultPrevented, true);
  await keyOn(page, active(), 'Home');
  assert.equal(active().dataset.at, 'L0/head/nodes');
  await keyOn(page, active(), 'ArrowDown');
  assert.equal(active().dataset.at, 'L1/head/nodes');
  await keyOn(page, active(), 'ArrowUp');
  assert.equal(active().dataset.at, 'L0/head/nodes');
  await keyOn(page, active(), 'End', { ctrlKey: true });
  assert.equal(active().dataset.at, 'broken/head/records', 'Ctrl+End: the last number of the matrix');
  await keyOn(page, active(), 'Home', { ctrlKey: true });
  assert.equal(active().dataset.at, 'L0/head/nodes');
  // Keys that are not the matrix's are left to the browser and to the rest of the page (Alt+← is the path's).
  for (const [name, fields] of [['ArrowLeft', { altKey: true }], ['ArrowRight', { shiftKey: true }], ['ArrowRight', { ctrlKey: true }], ['ArrowDown', { metaKey: true }], ['Tab', {}], ['Enter', {}], [' ', {}], ['a', {}]]) {
    event = await keyOn(page, active(), name, fields);
    assert.equal(event.defaultPrevented, false, `${name} ${JSON.stringify(fields)}`);
    assert.equal(active().dataset.at, 'L0/head/nodes');
  }
  const launcher = page.at('hm-launch', 'features');
  launcher.focus();
  event = await keyOn(page, launcher, 'ArrowDown');
  assert.equal(event.defaultPrevented, false, 'an arrow on a launcher is not the matrix\'s');
  same(active(), launcher);
  // The arrows alone reach every number and every review entry: down the heads, and right along each row.
  const reached = [];
  page.at('hm-num', stops()[0]).focus();
  for (const row of values.rows) {
    assert.equal(active().dataset.at, order(row)[0], row);
    for (;;) {
      reached.push(active().dataset.at);
      const before = active();
      await keyOn(page, before, 'ArrowRight');
      if (active() === before) break;
    }
    await keyOn(page, active(), 'Home');
    await keyOn(page, active(), 'ArrowDown');
  }
  assert.deepEqual(reached, nums().map((el) => el.dataset.at), 'in the order they are read');
  // A number that was pressed is the stop when Home is come back to.
  const pressed = page.at('hm-num', 'L3/implements/none');
  const moves = pressed.scrolledTo; // the walk above went over it once
  await page.press(pressed);
  assert.equal(pressed.scrolledTo, moves, 'a press moves nothing: the number is under the pointer');
  await page.back();
  assert.deepEqual(stops(), ['L3/implements/none']);
  page.done();
});

test('Home stands in the start of the Connections tab, between its search button and the Nodes opened last, in every state of that start and nowhere else', async (t) => {
  const page = mount(t);
  assert.equal(page.srv.homes(), 0, 'nothing is asked for before the page has read its first address');
  await page.read();
  const parts = () => page.focusRoot.querySelector('.fx-start').children.map((el) => `${el.localName}${el.className ? `.${el.className.split(' ')[0]}` : ''}`);
  assert.deepEqual(parts(), ['h3', 'p.fx-lead', 'p.fx-search', 'section.hm', 'h4', 'ul.fx-recent']);
  assert.equal(page.focusRoot.querySelector('.fx-start h3').textContent, S.focus.start, 'the start says what it said');
  assert.equal(page.act('search').length, 1);
  assert.equal(page.all('.fx-recent li').length, 8, 'the 8 Nodes opened last');
  assert.equal(page.focusRoot.querySelector('.hm h4').textContent, H.title);
  assert.equal(page.focusRoot.querySelector('.hm').getAttribute('aria-labelledby'), page.focusRoot.querySelector('.hm h4').getAttribute('id'));
  assert.equal(page.all('td.hm-cell').length, CELLS);
  assert.equal(page.srv.homes(), 1);
  const box = page.focusRoot.querySelector('.hm');
  // "No such Node" and "cannot be shown" keep their words, with Home under them.
  await page.open('#focus/node/n_nobody_here');
  assert.equal(page.focusRoot.querySelector('.fx-start h3').textContent, S.focus.unknown);
  assert.deepEqual(parts(), ['h3', 'p.note', 'p.fx-lead', 'p.fx-search', 'section.hm', 'h4', 'ul.fx-recent']);
  // (An address of a kind the screen does not show yet. A file's address is no longer one: it opens the
  // file's screen, scope.test.mjs.)
  await page.open('#focus/view/v_cart_api');
  assert.equal(page.focusRoot.querySelector('.fx-start h3').textContent, S.focus.unshowable);
  assert.deepEqual(parts(), ['h3', 'p.fx-lead', 'p.fx-search', 'section.hm', 'h4', 'ul.fx-recent']);
  same(page.focusRoot.querySelector('.hm'), box, 'the same box, drawn once');
  assert.equal(page.all('td.hm-cell').length, CELLS);
  // A Node on the screen: Home is not on the page.
  await page.open('#focus/node/n_api_order');
  assert.equal(page.focusRoot.querySelectorAll('.hm').length, 0);
  assert.equal(page.focus.target, 'n_api_order');
  // The start again, and its list of Nodes drawn anew under the keyboard: the number keeps the keyboard, nothing is asked.
  await page.back();
  const number = page.at('hm-num', 'L2/head/nodes');
  number.focus();
  page.focus.recentChanged();
  same(page.dom.document.activeElement, number, 'the keyboard stays on the number');
  assert.equal(page.srv.homes(), 1, 'Home was read once in all of this');
  page.done();
});

test('Home is asked for only where it is shown: not behind a list or a Node the page opened on, and once when the start is shown', async (t) => {
  const page = await list(t, '#find/workflows');
  assert.equal(page.srv.homes(), 0);
  await page.open('#focus/node/n_api_order');
  assert.equal(page.srv.homes(), 0);
  await page.open('#focus');
  assert.equal(page.srv.homes(), 1);
  assert.equal(page.all('td.hm-cell').length, CELLS);
  await page.back();
  await page.back(-1);
  await page.back(2);
  assert.equal(page.nav.read(), '#focus');
  assert.equal(page.srv.homes(), 1, 'Back and Forward ask for nothing more');
  page.done();
});

test('while Home is read the start says so; a failed read shows the server\'s error and Try again, and the rest of the start stays', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.read();
  const box = page.focusRoot.querySelector('.hm');
  assert.equal(box.getAttribute('aria-busy'), 'true');
  assert.equal(page.focusRoot.querySelector('.hm-reading').textContent, H.reading, 'the start says that it is reading, not an empty matrix');
  assert.equal(page.focusRoot.querySelector('.hm-live').textContent, H.reading);
  assert.equal(page.all('td.hm-cell').length, 0);
  assert.equal(page.act('search').length, 1);
  assert.equal(page.all('.fx-recent li').length, 8);
  const busy = errorSample('the store is being written');
  page.srv.errors.set('home', { code: busy.body.error.code, message: busy.body.error.message, status: busy.status });
  await page.srv.free();
  assert.equal(box.getAttribute('aria-busy'), 'false');
  let error = page.focusRoot.querySelector('.hm .error');
  assert.equal(error.dataset.code, 'STORE_BUSY', '423 is shown as the other screens show it');
  assert.equal(error.getAttribute('role'), 'alert');
  assert.ok(error.textContent.includes(busy.body.error.code));
  assert.deepEqual(page.calls.failures, ['home STORE_BUSY'], 'the page is told, as by every other pane');
  assert.equal(page.focusRoot.querySelector('.hm-live').textContent, H.failedLead);
  assert.equal(page.act('hm-retry')[0].textContent, S.retry);
  assert.equal(page.all('td.hm-cell').length, 0);
  assert.equal(page.act('search').length, 1, 'the search button of the start is still there');
  assert.equal(page.all('.fx-recent li').length, 8);
  await settled();
  await settled();
  assert.equal(page.srv.homes(), 1, 'nothing is read again by itself');
  // Try again fails again (500), then succeeds; the keyboard goes with the button to Home's heading.
  page.srv.errors.set('home', { code: 'INTERNAL_ERROR', message: 'the aggregate could not be built', status: 500 });
  await page.press(page.act('hm-retry')[0]);
  error = page.focusRoot.querySelector('.hm .error');
  assert.equal(error.dataset.code, 'INTERNAL_ERROR');
  assert.deepEqual(page.calls.failures, ['home STORE_BUSY', 'home INTERNAL_ERROR']);
  same(page.dom.document.activeElement, page.act('hm-title')[0], 'the button went with its error box');
  page.srv.errors.delete('home');
  await page.press(page.act('hm-retry')[0]);
  assert.equal(page.all('td.hm-cell').length, CELLS);
  assert.equal(page.all('.hm .error').length, 0);
  assert.equal(page.srv.homes(), 3);
  assert.equal(page.focusRoot.querySelector('.hm-live').textContent, H.shown);
  same(page.dom.document.activeElement, page.act('hm-title')[0]);
  page.done();
});

test('a write of the Review tab marks Home and the open list: behind that tab nothing is asked, and each is read once when it is shown next', async (t) => {
  // app.mjs hands the Review tab `onWrite: () => { home.reload(); find.reload(); }`: a batch or a defer
  // changes the work folder, which Home's review entries and the rows of a list count from, and no
  // "model changed" follows it.
  const page = await start(t);
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  const asked = () => [page.srv.homes(), page.srv.finds().length];
  assert.deepEqual(asked(), [1, 1]);
  page.find.keep();
  page.calls.view = 'review'; // the Review tab is the one on screen
  page.home.reload();
  page.find.reload();
  await settled();
  assert.deepEqual(asked(), [1, 1], 'neither is on screen: nothing is asked');
  page.calls.view = 'focus'; // back on the Connections tab, which shows the list it showed
  page.find.show();
  await settled();
  assert.deepEqual(asked(), [1, 2], 'the list is read again, and Home not yet');
  await page.open('#focus');
  assert.deepEqual(asked(), [2, 2], 'Home is read when its start is shown');
  await page.open('#focus/node/n_api_order');
  await page.back();
  assert.deepEqual(asked(), [2, 2], 'and once: a later showing asks nothing');
  page.done();
});

// How the person comes back to the Connections tab: the tab button ends in focus.show() (app.mjs setView);
// Back or the address ends in the page reading its address, which shows the screen too.
for (const [by, back] of [['the tab button', (page) => page.focus.show()], ['the address', (page) => page.read()]]) {
  test(`the start under a Node the model does not have shows Home as well: after a write of the Review tab it is read again when the tab is shown by ${by}`, async (t) => {
    const page = await list(t, '#focus/node/n_nobody_here');
    const count = () => page.at('hm-num', 'L6/head/nodes').textContent;
    assert.equal(page.focus.state, 'unknown');
    assert.equal(page.focus.target, 'n_nobody_here', 'the start keeps the Node the address named');
    assert.equal(page.focusRoot.querySelector('.fx-start h3').textContent, S.focus.unknown);
    assert.equal(page.srv.homes(), 1, 'Home is read under "no such Node"');
    assert.equal(count(), '10');
    page.calls.view = 'review'; // the Review tab is the one on screen, and writes (a defer, a batch)
    page.home.reload();
    page.find.reload();
    await settled();
    assert.equal(page.srv.homes(), 1, 'behind the Review tab nothing is asked');
    page.srv.home = bigHome(); // what the server counts after the write
    page.calls.view = 'focus';
    await back(page);
    await settled();
    assert.equal(page.focus.state, 'unknown');
    assert.equal(page.srv.homes(), 2, 'Home is read again when its start is shown next');
    assert.equal(count(), '171', 'and shows the numbers of now');
    await back(page);
    await settled();
    assert.equal(page.srv.homes(), 2, 'once: a later showing asks nothing');
    page.done();
  });
}

test('"model changed" reads Home again once when it is on screen, and when it is shown next when it is not; nothing is read again by itself', async (t) => {
  const page = await start(t);
  const again = () => { page.home.reload(); page.find.reload(); page.focus.reload(); }; // what app.mjs reloadAll tells the three screens
  const count = () => page.at('hm-num', 'L6/head/nodes').textContent;
  page.srv.home = bigHome();
  again();
  await settled();
  assert.equal(page.srv.homes(), 2, 'one read, though the start was drawn again as well');
  assert.equal(count(), '171', 'the numbers are the new answer\'s');
  // Behind a Node: nothing is read for Home until the start is shown.
  await page.open('#focus/node/n_api_order');
  page.srv.home = structuredClone(HOME);
  again();
  await settled();
  assert.equal(page.srv.homes(), 2);
  await page.back();
  assert.equal(page.srv.homes(), 3, 'the start is shown: Home is read now');
  assert.equal(count(), '10');
  // Behind a list: the list is read again at its page; Home when the start is shown.
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  const lists = page.srv.finds().length;
  page.srv.home = bigHome();
  again();
  await settled();
  assert.equal(page.srv.finds().length, lists + 1);
  assert.deepEqual(page.srv.last().params, { kind: 'nodes', row: 'L6', limit: PAGE });
  assert.equal(total(page), L.total.nodes(171));
  assert.equal(page.srv.homes(), 3);
  await page.press(page.act('home', page.findRoot)[0]);
  assert.equal(page.srv.homes(), 4);
  assert.equal(count(), '171');
  // Nothing more without the person asking: a drawing of the start, Back, Forward.
  const asked = page.srv.asked.length;
  page.focus.recentChanged();
  await page.back();
  await page.back(1);
  await settled();
  assert.equal(page.srv.asked.length, asked);
  page.done();
});

test('an answer of Home or of a list made from another snapshot than the page stands on lights "model changed" at once; nothing is read again by itself, and a dropped answer lights nothing', async (t) => {
  const page = await start(t);
  const count = () => page.at('hm-num', 'L6/head/nodes').textContent;
  const snapshot = (letter) => letter.repeat(64);
  const lit = () => !page.changed.hidden;
  const again = (hash) => { page.status.setLoaded(hash); page.home.reload(); page.find.reload(); page.focus.reload(); }; // app.mjs reloadAll: the project's facts, then the screens
  assert.equal(lit(), false, 'Home was made from the snapshot the page stands on');
  // The model is written in a terminal. The page cannot know yet, and asks nothing by itself.
  page.srv.home = bigHome();
  page.srv.home.gui.snapshotHash = snapshot('a');
  await settled();
  assert.deepEqual([lit(), page.srv.homes(), count()], [false, 1, '10']);
  // The number is pressed: its list is of the model of now, and says that the page is not.
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  assert.equal(total(page), L.total.nodes(171), 'the list has the total of now');
  assert.equal(lit(), true, '"model changed" is lit with the answer, without a status poll');
  await page.back();
  assert.deepEqual([lit(), page.srv.homes(), count()], [true, 1, '10'], 'Home is marked as old and is not read again by itself');
  // "Model changed" is pressed: the page stands on the new snapshot, and the same answers light nothing.
  again(snapshot('a'));
  await settled();
  assert.deepEqual([lit(), page.srv.homes(), count()], [false, 2, '171']);
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  assert.equal(lit(), false, 'a list of the snapshot the page stands on');
  await page.back();
  // Home's own answer: a write of the Review tab marks Home, and it is read when it is shown, from a model written meanwhile.
  page.srv.home.gui.snapshotHash = snapshot('b');
  page.calls.view = 'review';
  page.home.reload();
  page.calls.view = 'focus';
  page.focus.show();
  await settled();
  assert.deepEqual([lit(), page.srv.homes()], [true, 3], 'the answer of Home lights it as well');
  // A dropped answer lights nothing: the read before "model changed" answers late, with the snapshot the page stood on before.
  page.srv.hold();
  page.home.reload(); // a read of Home is on its way
  await settled();
  again(snapshot('b')); // "model changed": a second read, and the first is dropped
  await settled();
  assert.equal(page.srv.waiting.length, 2);
  page.srv.home.gui.snapshotHash = snapshot('a');
  await page.srv.release(0);
  assert.equal(lit(), false, 'the late answer names an older snapshot and is dropped');
  page.srv.home.gui.snapshotHash = snapshot('b');
  await page.srv.free();
  assert.deepEqual([lit(), page.srv.homes()], [false, 5]);
  page.done();
});

test('a late answer of Home never acts: one of a read the model was read again under is dropped, and one that arrives behind a Node takes neither the screen nor the keyboard', async (t) => {
  const page = mount(t);
  const count = () => page.at('hm-num', 'L6/head/nodes').textContent;
  page.srv.hold();
  await page.read(); // the first read waits
  page.home.reload(); // "model changed": a second read
  await settled();
  assert.equal(page.srv.waiting.length, 2);
  page.srv.errors.set('home', { code: 'INTERNAL_ERROR', message: 'late', status: 500 });
  await page.srv.release(0); // the first read fails, late
  assert.equal(page.focusRoot.querySelector('.hm').getAttribute('aria-busy'), 'true', 'Home is still being read');
  assert.equal(page.all('.hm .error').length, 0);
  assert.deepEqual(page.calls.failures, []);
  page.srv.errors.delete('home');
  page.srv.home = bigHome();
  await page.srv.release(0);
  assert.equal(count(), '171');
  // The other order: the newer read answers first, then the older one arrives with other numbers.
  page.home.reload();
  page.home.reload();
  await settled();
  assert.equal(page.srv.waiting.length, 2);
  page.srv.home = structuredClone(HOME);
  await page.srv.release(1);
  assert.equal(count(), '10');
  page.srv.home = structuredClone(EMPTY);
  await page.srv.release(0);
  assert.equal(count(), '10', 'the late answer is dropped');
  assert.equal(page.focusRoot.querySelector('.hm').getAttribute('aria-busy'), 'false');
  // The person opens a Node while Home is read: the answer is kept for the start and takes nothing now.
  page.home.reload();
  await settled();
  await page.open('#focus/node/n_api_order');
  const title = page.focusRoot.querySelector('[data-act=title]');
  title.focus();
  page.srv.home = bigHome();
  await page.srv.free();
  same(page.dom.document.activeElement, title, 'the keyboard stays on the Node');
  assert.equal(page.focusRoot.querySelectorAll('.hm').length, 0, 'the screen of the Node is not drawn over');
  const asked = page.srv.homes();
  await page.back();
  assert.equal(count(), '171', 'the start shows the answer that came meanwhile');
  assert.equal(page.srv.homes(), asked, 'without asking again');
  page.done();
});

// --- the lists ------------------------------------------------------------------------------------------
const layerName = (layer) => S.focus.group.layer(layer, NAMES[layer]);
const unitOf = (result) => (result.kind === 'files' || result.query.mark === 'files' ? 'files' : result.kind === 'broken' ? 'records' : result.kind === 'ids' && ['quality', 'findings'].includes(result.query.item) ? 'findings' : 'nodes');
const subject = (page) => page.findRoot.querySelector('.fl-subject');
const why = (row) => row.querySelector('.fl-why');
const rangeOf = (page) => page.findRoot.querySelector('.fl-range').textContent;

test('every sample of a list the contract has is drawn as it stands: its name, its total, its rows in the server\'s order with a reason each, the server\'s command or the sentence that there is none, and the line of a cut page', async (t) => {
  const page = mount(t, { hash: '#find/nodes' });
  await page.read();
  const reach = OWN.flatMap((kind) => Object.entries(lens.CONTRACT.routes[kind].samples).map(([name, answer]) => ({ kind, name, answer })));
  for (const { kind, name, answer } of [...samplesOf(), ...reach]) {
    const { result } = answer;
    // A sample asked with a limit of its own (offset 59 of a cut page) is drawn under the address of the page that holds its row.
    const hash = findAddress(findQuery({ kind, ...result.query, offset: result.offset - (result.offset % PAGE) }));
    page.srv.fixed.clear();
    page.srv.fixed.set(hash, answer);
    await page.open(hash);
    page.find.reload(); // the address may be the one that is shown: read it again, now with this sample
    await settled();
    const at = `${kind}: ${name}`;
    assert.equal(page.title().textContent, L.title[result.head.title], at);
    assert.equal(total(page), L.total[unitOf(result)](result.total), at);
    assert.equal(page.rows().length, result.rows.length, at);
    assert.ok(page.rows().length <= PAGE);
    const line = page.all('.fl-cli', page.findRoot);
    assert.equal(line.length, 1, `${at}: one line about the command`);
    if (result.head.cli === null) {
      assert.equal(line[0].textContent, L.noCommand, at);
      assert.equal(line[0].querySelector('.cli'), null);
    } else {
      assert.equal(line[0].querySelector('.cli').getAttribute('title'), `${S.cliTitle}\n${result.head.cli}`, `${at}: the command is the server's text`);
      assert.equal(line[0].querySelector('.cli').textContent, result.head.cli.split(' --project')[0]);
      assert.ok(line[0].textContent.includes(result.head.field === '' ? L.fieldList : L.field(result.head.field)), `${at}: where the number is in the output`);
    }
    const cut = page.all('.fl-cut', page.findRoot);
    assert.equal(cut.length, result.cut === null ? 0 : 1, at);
    if (result.cut !== null) assert.equal(cut[0].textContent, L.cut(result.cut.chars, result.cut.bindings || 0));
    if (kind === 'files' || result.query.mark === 'files') assert.deepEqual(texts(page.all('.fl-file > .fl-path', page.findRoot)), result.rows.map((row) => row.path), at);
    else if (kind === 'broken') assert.deepEqual(texts(page.all('.fl-record .key', page.findRoot)), result.rows.map((row) => row.id), at);
    else assert.deepEqual(keysOf(page), result.rows.map((row) => row.key), at);
    for (const row of page.rows()) assert.ok(why(row).textContent.trim().length > 3 && ![...values.whyKinds, ...LENS.whyKinds.reach].includes(why(row).textContent.trim()), `${at}: every row says why it is here, in words`);
    if (kind === 'rules') assert.deepEqual(texts(page.all('.fl-rstatus', page.findRoot)), result.rows.map((row) => L.ruleStatus[row.status]), at);
    if (!result.rows.length) assert.equal(page.all('.fl-empty', page.findRoot).length, 1, `${at}: a page without rows says so`);
  }
  assert.deepEqual(page.calls.failures, []);
  page.done();
});

test('the head of a list says what it lists: its name, what it is about, how many, and the way back to the start', async (t) => {
  const page = await list(t, '#find/nodes?row=L6&col=implements&mark=none');
  assert.equal(page.title().textContent, L.title['nodes.cell']);
  assert.equal(subject(page).textContent, L.subject.cellCode(layerName('L6'), S.focus.relation.implements, H.cellMark.none));
  assert.equal(seen(page.findRoot.querySelector('.fl-total')), `${L.total.nodes(4)} · ${L.range(1, 4, 4)}`);
  assert.equal(page.act('home', page.findRoot)[0].textContent, L.back);
  assert.equal(page.live(), L.opened(L.title['nodes.cell'], 1, 4, 4), 'a screen reader hears what opened');
  assert.equal(page.findRoot.querySelector('.fl-rows').getAttribute('aria-label'), L.rows(L.title['nodes.cell'], 1, 4, 4));
  assert.deepEqual(page.findRoot.querySelector('.fl-head').children.map((el) => el.className || el.localName),
    ['fl-back', 'h3', 'fl-subject', 'fl-total', 'fl-cli note'], 'the way back, the name, the subject, the total, the command');
  for (const [hash, title, words, n] of [
    ['#find/nodes?row=L3&col=L2&mark=confirmed', 'nodes.cell', L.subject.cellLayer(layerName('L3'), layerName('L2'), H.cellMark.confirmed), 4],
    ['#find/nodes?row=L3&mark=suggested', 'nodes.bar', L.subject.bar(layerName('L3'), H.barMark.suggested), 1],
    ['#find/nodes?row=L3', 'nodes.layer', L.subject.layer(layerName('L3')), 9],
    ['#find/suggested?row=L3&col=L0', 'suggested.cell', L.subject.cellLayer(layerName('L3'), layerName('L0'), H.cellMark.suggested), 1],
    ['#find/suggested?row=L3', 'suggested.layer', L.subject.layer(layerName('L3')), 1],
    ['#find/ids?item=change&change=cs_20261110_cart', 'ids.change', `${L.subject.change} cs_20261110_cart`, 3],
    ['#find/ids?item=document&file=f_3b1c9d0e7a2f4c55', 'ids.document', `${L.subject.document} docs/spec/orders.md`, 5],
    ['#find/ids?item=document&file=f_3b1c9d0e7a2f4c55&row=L1', 'ids.document', `${L.subject.document} docs/spec/orders.md · ${L.subject.layer(layerName('L1'))}`, 2]]) {
    await page.open(hash);
    assert.equal(page.title().textContent, L.title[title], hash);
    assert.equal(subject(page).textContent, words, hash);
    assert.equal(total(page), L.total.nodes(n), hash);
  }
  // A list without a subject has no such line; a list of other things than Nodes counts those.
  for (const [hash, count] of [['#find/nodes', L.total.nodes(53)], ['#find/workflows', L.total.nodes(5)], ['#find/broken', L.total.records(2)], ['#find/ids?item=quality', L.total.findings(3)],
    ['#find/ids?item=findings', L.total.findings(5)]]) {
    await page.open(hash);
    assert.equal(subject(page), null, hash);
    assert.equal(total(page), count, hash);
  }
  // The files of a rule: the rule by key and title, from the answer; it leads back to the rule's scope,
  // where the count the list was opened from is.
  await page.open('#find/files?rule=n_rule_000&judgement=deviates');
  assert.equal(page.title().textContent, L.title['files.deviates']);
  assert.equal(subject(page).textContent, `${L.subject.rule} RULE-000Rule 0${L.subject.toScope}`);
  assert.equal(page.act('subject', page.findRoot)[0].title, L.subject.scope('RULE-000'));
  assert.equal(total(page), L.total.files(2));
  await page.press(page.act('subject', page.findRoot)[0]);
  assert.deepEqual([page.calls.nodes, page.calls.addresses], [[], ['#focus/rule/n_rule_000']]);
  assert.equal(page.nav.read(), '#focus/rule/n_rule_000');
  assert.equal(page.focusRoot.querySelector('#fx-scope-head').textContent, S.focus.rule.head, 'the Rule scope lens of the rule');
  page.done();
});

test('the command of a list is copied whole, as the server wrote it; the page writes no command of its own', async (t) => {
  const copied = [];
  const before = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (text) => { copied.push(text); } } }, configurable: true });
  t.after(() => { if (before) Object.defineProperty(globalThis, 'navigator', before); else delete globalThis.navigator; });
  const page = await list(t, '#find/nodes?row=L6');
  const command = sample('nodes', 'the Nodes of one layer').result.head.cli.replace('--layer L1', '--layer L6'); // the stand-in's command is this sample's, for the layer asked
  const control = page.findRoot.querySelector('.fl-cli .cli');
  assert.equal(control.className, 'cli', 'the copy control of the Overview\'s cards');
  assert.equal(control.getAttribute('title'), `${S.cliTitle}\n${command}`);
  await page.press(control);
  assert.deepEqual(copied, [command]);
  assert.deepEqual(page.calls.toasts, [S.copied]);
  assert.equal(page.srv.finds().length, 1, 'copying asks the server for nothing');
  await page.open('#find/nodes?row=L6&col=implements&mark=confirmed');
  assert.equal(page.findRoot.querySelector('.fl-cli').textContent, L.noCommand, 'no command prints the number of a cell: the list says so');
  assert.equal(page.all('.cli', page.findRoot).length, 0);
  const source = here('../find.mjs');
  assert.doesNotMatch(source, /inspan |--project|--layer|--limit|--summary|\bcli\s*=|`\$\{[^}]*cli/, 'find.mjs holds no command text and makes none');
  page.done();
});

test('a Node row shows the layer by colour, the key, the title, the type, the lifecycle and its marks by symbol and word, and says in words why it is in the list', async (t) => {
  const page = await list(t, '#find/nodes?row=L3&col=L2&mark=confirmed');
  let row = page.rows()[0];
  assert.equal(row.querySelector('.key').textContent, 'UX-000');
  assert.equal(row.querySelector('.fl-title').textContent, 'Node 0 of L3');
  assert.equal(row.querySelector('.dot').style.props.background, 'var(--layer-3)', 'the colour is the layer\'s');
  assert.equal(row.querySelector('.dot').getAttribute('aria-hidden'), 'true');
  assert.equal(row.querySelector('.fl-layer').textContent, 'L3', 'and the layer is written too');
  assert.equal(row.querySelector('.fl-type').textContent, 'requirement');
  assert.equal(row.querySelector('.fl-life').textContent, `◆ ${S.focus.lifecycle.approved}`);
  assert.equal(row.querySelector('.fl-marks'), null, 'no mark, no place for one');
  // An Edge into the column's layer: how many, and one of them by type, status and the Node at its other end.
  assert.equal(seen(why(row)), `${L.why.edges} ●2 ◌1 · ●depends_on → PRD-004`);
  assert.ok(why(row).textContent.includes(S.focus.counts(2, 1)) && why(row).textContent.includes(S.edgeStatus.confirmed), 'the symbols have words for assistive technology');
  // Code of a relation: how many bindings, and one by path and unit name.
  await page.open('#find/nodes?row=L6&col=implements&mark=confirmed');
  assert.equal(seen(why(page.rows()[0])), `${L.why.bindings(S.focus.relation.implements)} ●3 ◌1 · ●frontend/src/cart/api/client.ts addItem · ${L.whyMore.conditioned(1)}`);
  await page.open('#find/nodes?row=L6&col=verifies&mark=none');
  assert.equal(why(page.rows()[0]).textContent, L.why.expected(S.focus.relation.verifies));
  await page.open('#find/nodes?row=L6');
  assert.equal(why(page.rows()[0]).textContent, L.why.layer);
  await page.open('#find/nodes?row=L3&mark=none');
  assert.equal(why(page.rows()[0]).textContent, L.why.marks);
  assert.deepEqual(texts(page.rows()[0].querySelectorAll('.fl-mark')), [`— ${S.focus.marks.isolated}`]);
  assert.equal(page.rows()[0].querySelector('.fl-mark').getAttribute('title'), S.focus.markTitle.isolated);
  // The marks of the gaps: isolated, suggested only, expected code missing (with the relations).
  await page.open('#find/gaps');
  assert.deepEqual(texts(page.rows()[0].querySelectorAll('.fl-mark')), [`— ${S.focus.marks.isolated}`]);
  assert.deepEqual(texts(page.rows()[6].querySelectorAll('.fl-mark')), [`◌ ${S.focus.marks.suggestedOnly}`]);
  await page.open('#find/features?code=unconfirmed');
  assert.deepEqual(texts(page.rows()[0].querySelectorAll('.fl-mark')), [`△ ${S.focus.marks.missing}: ${S.focus.relation.implements}`]);
  assert.equal(page.rows()[0].querySelector('.fl-type').textContent, 'feature_spec');
  // The other reasons.
  await page.open('#find/ids?item=quality');
  assert.deepEqual(page.rows().slice(0, 2).map((el) => why(el).textContent), [L.why.finding('node.suggested_only', 1), L.why.finding('node.unknown_type', 2)]);
  await page.open('#find/ids?item=noTests');
  assert.equal(why(page.rows()[0]).textContent, L.why.item);
  await page.open('#find/ids?item=document&file=f_3b1c9d0e7a2f4c55');
  assert.deepEqual(page.rows().slice(0, 2).map((el) => why(el).textContent), [L.why.source.exact, L.why.source.approx]);
  await page.open('#find/ids?item=change&change=cs_20261110_cart');
  assert.deepEqual(page.rows().slice(0, 2).map((el) => why(el).textContent), [L.why.change.trigger, L.why.change.written]);
  page.srv.fixed.set('#find/nodes?row=L5', sample('nodes', 'the Nodes a cell expects code of and has none'));
  await page.open('#find/nodes?row=L5');
  assert.equal(why(page.rows()[0]).textContent, `${L.why.expected(S.focus.relation.verifies)} · ${L.whyMore.conditioned(1)}`, 'code on dead or stale files is said apart');
  page.done();
});

test('rows stand in the server\'s order: the page never sorts them again', async (t) => {
  const page = mount(t, { hash: '#find/nodes' });
  const answer = like(sample('nodes', 'every Node, the first page'), {});
  const keys = answer.result.rows.map((row) => row.key);
  const sorted = [...keys].sort();
  for (const order of [[...sorted].reverse(), sorted, [sorted[2], sorted[0], sorted[3], sorted[1]]]) {
    answer.result.rows = order.map((name) => sample('nodes', 'every Node, the first page').result.rows.find((row) => row.key === name));
    page.srv.fixed.set('#find/nodes', structuredClone(answer));
    await page.read();
    page.find.reload();
    await settled();
    assert.deepEqual(keysOf(page), order);
  }
  assert.doesNotMatch(here('../find.mjs'), /\.sort\(|\.reverse\(|localeCompare/, 'find.mjs sorts nothing');
  assert.ok(page.srv.faults.length > 0 && page.srv.faults.every((fault) => / in the order of the contract$/.test(fault)), 'the stand-in saw the order of these answers, and nothing else was wrong');
});

test('a page of the files of a reach whose rows carry fewer bindings says so: each row shows that many and +N, and the note names the bindings', async (t) => {
  const answer = lens.sample('reach', 'a page of files whose rows carry fewer bindings to stay within the cap');
  const { result } = answer;
  assert.deepEqual(result.cut, { chars: 16, bindings: 3 });
  const hash = findAddress(findQuery({ kind: 'reach', ...result.query, offset: result.offset - (result.offset % PAGE) }));
  const page = mount(t, { hash });
  page.srv.fixed.set(hash, answer);
  await page.read();
  assert.equal(page.rows().length, result.rows.length);
  page.rows().forEach((row, at) => {
    const binds = row.querySelectorAll('.fl-bind');
    const more = result.rows[at].bindingTotal - result.rows[at].bindings.length;
    assert.equal(binds.filter((el) => !el.classList.contains('more')).length, 3, 'the bindings the row carries');
    assert.equal(binds.at(-1).textContent, L.whyMore.more(more), 'and how many it does not show');
  });
  const note = page.findRoot.querySelector('.fl-cut');
  for (const table of [EN, KO]) {
    const words = table.find.list.cut(16, 3);
    assert.notEqual(words, table.find.list.cut(16, 0), 'the words differ from a page whose texts alone were cut');
    assert.match(words, /16/);
    assert.match(words, table === EN ? /at most 3 of its bindings/ : /바인딩을 3개까지만/);
  }
  assert.equal(note.textContent, L.cut(16, 3));
  assert.match(EN.find.list.cut(16, 1), /at most 1 of its bindings/);
  page.done();
});

test('a rule row adds its status and the numbers of its files; each number opens the files of that rule and judgement, and 0 is text', async (t) => {
  const page = await list(t, '#find/rules');
  assert.equal(page.rows().length, 4);
  const cover = (at) => page.rows()[at].querySelectorAll('.fl-cnum').map((el) => seen(el));
  const C = L.coverage;
  assert.deepEqual(cover(0), [`${C.inScope} 70`, `${C.follows} 60`, `${C.deviates} 2`, `${C.mixed} 1`, `${C.linked} 3`, `${C.unjudged} 4`, `${C.boundOutsideScope} 1`]);
  assert.deepEqual(cover(1), [`${C.inScope} 10`, `${C.follows} 3`, `${C.deviates} 0`, `${C.mixed} 0`, `${C.linked} 3`, `${C.unjudged} 4`, `${C.boundOutsideScope} 1`]);
  assert.equal(page.rows()[0].querySelector('.fl-rstatus').textContent, L.ruleStatus.scoped);
  assert.equal(why(page.rows()[0]).textContent, L.why.scope(2, 0, 3));
  assert.deepEqual(page.act('cover', page.rows()[1]).map((el) => el.dataset.at), ['1/inScope', '1/follows', '1/linked', '1/unjudged', '1/boundOutsideScope'], 'a 0 opens nothing');
  assert.equal(page.at('cover', '0/follows', page.findRoot).getAttribute('aria-label'), L.coverageName('RULE-000', C.follows, 60), 'a number is named by its rule and what it counts');
  for (const [field, judgement, n] of [['inScope', null, 70], ['follows', 'follows', 60], ['deviates', 'deviates', 2], ['mixed', 'mixed', 1], ['linked', 'linked', 3], ['unjudged', 'unjudged', 4],
    ['boundOutsideScope', 'outside', 1]]) {
    await page.press(page.at('cover', `0/${field}`, page.findRoot));
    assert.deepEqual(page.srv.last().params, { kind: 'files', rule: 'n_rule_000', ...(judgement ? { judgement } : {}), limit: PAGE }, field);
    assert.equal(page.nav.read(), `#find/files?rule=n_rule_000${judgement ? `&judgement=${judgement}` : ''}`);
    assert.equal(total(page), L.total.files(n), `${field}: the list has as many files as the number says`);
    assert.equal(subject(page).textContent, `${L.subject.rule} RULE-000Rule 0${L.subject.toScope}`);
    await page.back();
    assert.equal(page.title().textContent, L.title['rules.all']);
  }
  // The row itself opens the rule at its scope: the entry `rules`.
  await page.press(page.at('row', '2', page.findRoot));
  assert.deepEqual([page.calls.nodes, page.calls.entries], [['n_rule_002'], ['rules']]);
  assert.equal(page.nav.read(), '#focus/rule/n_rule_002');
  page.done();
});

test('a row of the Nodes with suggested connections only adds "Review ›" to the address of the answer, only where the queue has something for it', async (t) => {
  const page = await list(t, '#find/suggested?row=L6', { home: bigHome() });
  assert.equal(page.rows().length, 11);
  const entries = page.act('review', page.findRoot);
  assert.deepEqual(entries.map((el) => el.dataset.at), ['0', '2', '4', '6', '8', '10'], 'the rows whose answer says the queue has suggested Edges');
  assert.ok(entries.every((el) => el.textContent === S.focus.group.review));
  assert.equal(entries[1].getAttribute('aria-label'), `${S.focus.group.reviewTitle} FEAT-002`);
  await page.press(entries[1]);
  assert.deepEqual(page.calls.review, ['#review/node/n_l6_002']);
  assert.equal(page.srv.finds().length, 1);
  await page.press(page.at('row', '1', page.findRoot));
  assert.deepEqual(page.calls.nodes, ['n_l6_001'], 'the row itself opens the Node');
  // The same Nodes as a part of the row's bar: the list has no review entry (and reads none).
  await page.open('#find/nodes?row=L6&mark=suggested');
  assert.equal(page.rows().length, 11);
  assert.equal(page.act('review', page.findRoot).length, 0);
  page.done();
});

test('a file row shows its path, the judgement, the state of the file, up to 6 bindings by relation, status and unit name, and the glob that matched; its path opens the file', async (t) => {
  assert.equal(BINDINGS, values.bindingsMax);
  assert.equal(GLOBS, values.matchedMax);
  const page = await list(t, '#find/files?rule=n_rule_000');
  assert.equal(total(page), L.total.files(70));
  assert.equal(page.rows().length, PAGE);
  const [first, second] = page.rows();
  assert.equal(first.querySelector('.fl-path').textContent, 'frontend/src/part000/api/client.ts');
  assert.equal(first.querySelector('.fl-judge').textContent, L.judgement.follows);
  assert.equal(first.querySelector('.pill'), null);
  assert.deepEqual(first.querySelectorAll('.fl-bind').map((el) => seen(el)), [`${S.focus.relation.follows} ●`, `${S.focus.relation.consumes} ◌unit_0_1`, `${S.focus.relation.consumes} ●unit_0_2`,
    `${S.focus.relation.consumes} ◌`, `${S.focus.relation.consumes} ●unit_0_4`, `${S.focus.relation.consumes} ◌unit_0_5`, L.whyMore.more(2)], '6 of the 8 bindings, and "+2"');
  assert.ok(first.querySelector('.fl-bind').textContent.includes(S.edgeStatus.confirmed), 'the status symbol has its word');
  assert.equal(seen(why(first)), `${L.why.glob} frontend/src/**/api/**, frontend/**/*.ts, **/client.ts ${L.whyMore.more(2)}`, 'the globs that matched, and how many more');
  assert.equal(second.querySelector('.pill').textContent, S.focus.group.condition.stale);
  assert.equal(seen(why(second)), `${L.why.glob} frontend/src/**/api/**`);
  // The one control of a row is its path, a button that opens the file's screen (#focus/file/<id>).
  page.rows().forEach((row, at) => {
    assert.equal(row.className, 'fl-row fl-file');
    const controls = [...new Set(['button', 'a', '[tabindex]', '[role]', '[data-act]', '[href]', '.link'].flatMap((selector) => row.querySelectorAll(selector)))];
    assert.deepEqual(controls.map((el) => `${el.localName}.${el.className}[${el.dataset.act}/${el.dataset.at}]`), [`button.fl-open fl-path[file/${at}]`]);
  });
  // A file bound to the rule outside its scope has no glob to name.
  await page.press(page.at('choice', 'outside', page.findRoot));
  assert.equal(why(page.rows()[0]).textContent, L.why.bound);
  await page.press(page.at('file', '0', page.findRoot));
  assert.deepEqual(page.calls.addresses, ['#focus/file/a_file_000']);
  assert.equal(page.nav.read(), '#focus/file/a_file_000');
  assert.equal(page.focusRoot.querySelector('h3[data-act=title]').textContent, 'frontend/src/a_file_000.ts', 'the screen of that file');
  same(page.dom.document.activeElement, page.focusRoot.querySelector('h3[data-act=title]'), 'the keyboard goes to its heading');
  await page.back();
  assert.equal(page.nav.read(), '#find/files?rule=n_rule_000&judgement=outside');
  page.done();
});

test('an answer that carries more bindings or globs than a row shows is not drawn further', async (t) => {
  const page = mount(t, { hash: '#find/files?rule=n_rule_api' });
  page.srv.raw = true; // an answer beyond the contract's caps reaches the page as it is
  const answer = sample('files', 'the files in the scope of a rule');
  const [row] = answer.result.rows;
  row.bindings = Array.from({ length: 20 }, (_, at) => ({ relation: 'consumes', status: 'confirmed', unit: `unit_${at}` }));
  row.bindingTotal = 20;
  row.why.matched = Array.from({ length: 9 }, (_, at) => `src/**/part${at}/**`);
  row.why.matchedTotal = 9;
  page.srv.fixed.set('#find/files?rule=n_rule_api', answer);
  await page.read();
  const first = page.rows()[0];
  assert.equal(first.querySelectorAll('.fl-unit').length, BINDINGS);
  assert.equal(first.querySelector('.fl-bind.more').textContent, L.whyMore.more(14));
  assert.equal(why(first).querySelectorAll('code').length, GLOBS);
  assert.ok(why(first).textContent.endsWith(L.whyMore.more(6)));
});

test('a broken record shows what it is, its id, its file and what is wrong with it, and opens in the details; the list stays', async (t) => {
  const page = await list(t, '#find/broken');
  const [edge, node] = page.rows();
  assert.equal(edge.querySelector('.fl-entity').textContent, S.broken.entity.edge);
  assert.equal(edge.querySelector('.key').textContent, 'e_bad_000');
  assert.equal(edge.querySelector('.fl-path').textContent, 'model/edges/e_bad_000.json');
  assert.equal(edge.querySelector('.fl-cause').textContent, S.broken.cause.invalid_json);
  assert.equal(why(edge).textContent, L.why.record(1));
  assert.equal(edge.querySelector('.fl-layer'), null);
  assert.equal(node.querySelector('.fl-entity').textContent, S.broken.entity.node);
  assert.equal(node.querySelector('.fl-title').textContent, 'API-001', 'a Node record that names its key shows it');
  assert.equal(node.querySelector('.fl-layer').textContent, 'L4');
  await page.press(page.at('row', '0', page.findRoot));
  assert.deepEqual(page.calls.broken, ['model/edges/e_bad_000.json']);
  assert.deepEqual(page.calls.nodes, []);
  assert.equal(page.nav.read(), '#find/broken');
  assert.equal(page.calls.center, 'find');
  assert.equal(page.srv.finds().length, 1);
  same(page.dom.document.activeElement, page.at('row', '0', page.findRoot), 'the keyboard stays on the row');
  page.done();
});

test('a Node row opens that Node on the Connections screen under its own address, with a new path, as a search pick does', async (t) => {
  const page = mount(t, { hash: '#find/gaps' });
  const answer = sample('gaps', 'every Node with a gap');
  answer.result.rows[0].id = 'n_api_order'; // a Node the stand-in of the Connections screen knows
  page.srv.fixed.set('#find/gaps', answer);
  await page.read();
  await page.press(page.at('row', '0', page.findRoot));
  assert.deepEqual(page.calls.nodes, ['n_api_order']);
  assert.deepEqual(page.calls.entries, ['link'], 'a row of a list is a link: it opens with the lens of that entry (Connections)');
  assert.equal(page.nav.read(), '#focus/node/n_api_order');
  assert.deepEqual(page.nav.hashes(), ['#find/gaps', '#focus/node/n_api_order'], 'one entry more');
  assert.equal(page.calls.center, 'focus');
  assert.equal(page.focus.target, 'n_api_order');
  assert.deepEqual(page.nav.state().focus.trail.map((step) => step.id), ['n_api_order'], 'a new path of one step');
  assert.equal(page.focusRoot.querySelector('[data-act=title]').textContent, '출고 지시 API');
  page.done();
});

test('a list offers the values of its one argument with a fixed list as buttons; a choice is a list of its own, from its first page', async (t) => {
  const page = await list(t, '#find/features');
  const picks = () => page.act('choice', page.findRoot).map((el) => [el.dataset.at, el.textContent, el.getAttribute('aria-pressed')]);
  assert.deepEqual(picks(), [['all', L.choice.all, 'true'], ['unconfirmed', L.choice.features.unconfirmed, 'false'], ['confirmed', L.choice.features.confirmed, 'false']]);
  const group = page.findRoot.querySelector('.fl-choices');
  assert.deepEqual([group.getAttribute('role'), group.getAttribute('aria-label')], ['group', L.choose]);
  await page.press(page.at('choice', 'unconfirmed', page.findRoot));
  assert.deepEqual(page.srv.last().params, { kind: 'features', code: 'unconfirmed', limit: PAGE });
  assert.equal(page.nav.read(), '#find/features?code=unconfirmed');
  assert.equal(total(page), L.total.nodes(5));
  assert.deepEqual(picks().map(([, , pressed]) => pressed), ['false', 'true', 'false'], 'the choice that is shown is marked by aria-pressed');
  same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the heading of the list that opened');
  const asked = page.srv.finds().length;
  await page.press(page.at('choice', 'unconfirmed', page.findRoot));
  assert.equal(page.srv.finds().length, asked, 'the choice that is shown asks for nothing');
  await page.open('#find/gaps');
  assert.deepEqual(picks().map(([value, words]) => [value, words]), [['all', L.choice.all], ...values.gaps.map((gap) => [gap, L.choice.gaps[gap]])]);
  await page.open('#find/rules?judgement=deviates');
  assert.deepEqual(picks(), [['all', L.choice.all, 'false'], ['deviates', L.choice.rules.deviates, 'true']]);
  await page.open('#find/files?rule=n_rule_000&judgement=mixed');
  assert.deepEqual(picks().map(([value, words]) => [value, words]), [['all', L.choice.all], ...values.fileJudgements.map((judgement) => [judgement, L.choice.files[judgement]])]);
  await page.press(page.at('choice', 'follows', page.findRoot));
  assert.deepEqual(page.srv.last().params, { kind: 'files', rule: 'n_rule_000', judgement: 'follows', limit: PAGE }, 'the files of the same rule');
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#find/files?rule=n_rule_000&judgement=follows&offset=50');
  await page.press(page.at('choice', 'all', page.findRoot));
  assert.equal(page.nav.read(), '#find/files?rule=n_rule_000', 'a choice opens its first page');
  await page.open('#find/nodes?row=L3');
  assert.deepEqual(picks().map(([value, words]) => [value, words]), [['all', L.choice.all], ...values.layers.map((layer) => [layer, layer])]);
  assert.equal(page.at('choice', 'L5', page.findRoot).getAttribute('title'), layerName('L5'));
  await page.press(page.at('choice', 'L5', page.findRoot));
  assert.equal(page.nav.read(), '#find/nodes?row=L5');
  assert.equal(total(page), L.total.nodes(6));
  await page.press(page.at('choice', 'all', page.findRoot));
  assert.equal(page.nav.read(), '#find/nodes');
  await page.open('#find/workflows');
  assert.deepEqual(picks(), [['all', L.choice.all, 'true'], ['some', L.choice.workflows.some, 'false'], ['none', L.choice.workflows.none, 'false']]);
  await page.press(page.at('choice', 'some', page.findRoot));
  assert.deepEqual(page.srv.last().params, { kind: 'workflows', breaks: 'some', limit: PAGE });
  await page.open('#find/reach?node=n_ux_outbound&dir=down&layer=L4');
  assert.deepEqual(picks().map(([value, words]) => [value, words]), [['all', L.choice.all], ...lens.CONTRACT.values.reachMarks.map((mark) => [mark, L.choice.reach[mark]])]);
  await page.press(page.at('choice', 'breaks', page.findRoot));
  assert.deepEqual(page.srv.last().params, { kind: 'reach', node: 'n_ux_outbound', dir: 'down', layer: 'L4', mark: 'breaks', limit: PAGE }, 'the same Node, direction and layer');
  for (const hash of ['#find/nodes?row=L3&mark=none', '#find/nodes?row=L3&col=L2&mark=confirmed', '#find/suggested', '#find/broken', '#find/ids?item=noTests']) {
    await page.open(hash);
    assert.equal(page.act('choice', page.findRoot).length, 0, hash);
  }
  page.done();
});

test('a list is turned a page at a time: which rows of how many, first, previous and next, the address of each page, the keyboard on the heading and the words a screen reader hears', async (t) => {
  const page = await list(t, '#find/nodes?row=L6', { home: bigHome() });
  const pager = () => ['first', 'prev', 'next'].map((act) => page.act(act, page.findRoot.querySelector('.fl-pager'))[0].getAttribute('aria-disabled')).join(' ');
  const name = L.title['nodes.layer'];
  assert.equal(page.rows().length, PAGE);
  assert.equal(rangeOf(page), '1–50 / 171');
  assert.equal(seen(page.findRoot.querySelector('.fl-total')), `${L.total.nodes(171)} · 1–50 / 171`);
  assert.equal(pager(), 'true true false', 'the first page: nothing before it');
  // The pages are turned under the rows and in the head: the keyboard lands on the heading, three stops before "Next".
  const head = page.findRoot.querySelector('.fl-head');
  const pagers = page.all('.fl-pager', page.findRoot);
  assert.deepEqual(pagers.map((el) => [el.localName, el.className, el.getAttribute('aria-label'), el.parentElement === head]), [['nav', 'fl-pager top', L.pages, true], ['nav', 'fl-pager', L.pages, false]]);
  assert.deepEqual(pagers.map((el) => el.querySelectorAll('button').map((button) => `${button.dataset.act} ${button.getAttribute('aria-disabled')}`)),
    [['first true', 'prev true', 'next false'], ['first true', 'prev true', 'next false']], 'the same three buttons in the same state');
  assert.deepEqual(head.children.map((el) => el.className || el.localName).slice(0, 6), ['fl-back', 'h3', 'fl-subject', 'fl-total', 'fl-pager top', 'fl-choices'], 'right after the heading and the total');
  assert.equal(page.all('.fl-range', page.findRoot).length, 1, 'the head says the rows once, in its total');
  await page.press(page.act('prev', page.findRoot)[0]);
  await page.press(page.act('first', page.findRoot)[0]);
  assert.equal(page.srv.finds().length, 1, 'a button that leads nowhere does nothing');
  assert.deepEqual(page.act('prev', page.findRoot).map((el) => [el.disabled, el.textContent]), [[false, S.focus.group.prev], [false, S.focus.group.prev]], 'it stays a button the keyboard can stand on');
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#find/nodes?row=L6&offset=50', 'the address changes with the page');
  assert.deepEqual(page.srv.last().params, { kind: 'nodes', row: 'L6', offset: 50, limit: PAGE });
  assert.equal(rangeOf(page), '51–100 / 171');
  assert.equal(keysOf(page)[0], 'FEAT-050');
  assert.equal(page.findRoot.querySelector('.fl-rows').getAttribute('aria-label'), L.rows(name, 51, 100, 171));
  assert.equal(pager(), 'false false false');
  same(page.dom.document.activeElement, page.title(), 'the keyboard lands on the heading of the list');
  assert.equal(page.live(), L.opened(name, 51, 100, 171));
  await page.press(page.act('next', page.findRoot)[0]);
  await page.press(page.act('next', page.findRoot)[1]); // the one under the rows
  assert.equal(page.nav.read(), '#find/nodes?row=L6&offset=150');
  assert.equal(rangeOf(page), '151–171 / 171');
  assert.equal(page.rows().length, 21);
  assert.equal(pager(), 'false false true', 'the last page: nothing after it');
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(page.srv.finds().length, 4);
  await page.press(page.act('prev', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#find/nodes?row=L6&offset=100');
  assert.equal(rangeOf(page), '101–150 / 171');
  await page.press(page.act('first', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#find/nodes?row=L6');
  assert.equal(rangeOf(page), '1–50 / 171');
  assert.deepEqual(page.nav.hashes(), ['#find/nodes?row=L6', '#find/nodes?row=L6&offset=50', '#find/nodes?row=L6&offset=100', '#find/nodes?row=L6&offset=150', '#find/nodes?row=L6&offset=100',
    '#find/nodes?row=L6'], 'every page is an entry of the history');
  // A list of one page has no pager.
  await page.open('#find/nodes?row=L3');
  assert.equal(page.rows().length, 9);
  assert.equal(page.all('.fl-pager', page.findRoot).length, 0);
  // An offset past the end: an empty page that says so and offers the first page.
  await page.open('#find/nodes?row=L0&offset=50');
  assert.equal(page.rows().length, 0);
  const empty = page.findRoot.querySelector('.fl-empty.past');
  assert.ok(empty.textContent.startsWith(L.past(3)));
  assert.equal(total(page), L.total.nodes(3), 'the total is still the list\'s');
  assert.equal(page.live(), L.openedPast(name, 3));
  assert.equal(pager(), 'false false true');
  await page.press(page.act('first', empty)[0]);
  assert.equal(page.nav.read(), '#find/nodes?row=L0');
  assert.equal(page.rows().length, 3);
  page.done();
});

test('a list never draws more than 50 rows, whatever its total and whatever the answer carries', async (t) => {
  const page = await list(t, '#find/nodes', { home: bigHome() });
  assert.equal(total(page), L.total.nodes(214));
  assert.equal(page.rows().length, PAGE);
  assert.deepEqual(page.srv.last().params, { kind: 'nodes', limit: PAGE });
  await page.open('#find/ids?item=noCode');
  assert.equal(total(page), L.total.nodes(140));
  assert.equal(page.rows().length, PAGE);
  // An answer with more rows than a page (no server of the contract sends one).
  page.srv.raw = true;
  const answer = sample('nodes', 'every Node, the first page');
  answer.result.rows = Array.from({ length: 80 }, (_, at) => like(answer.result.rows[0], { id: `n_more_${at}`, key: `MORE-${at}` }));
  answer.result.total = 80;
  page.srv.fixed.set('#find/nodes?row=L2', answer);
  await page.open('#find/nodes?row=L2');
  assert.equal(page.rows().length, PAGE);
  assert.equal(keysOf(page).at(-1), 'MORE-49');
  assert.equal(rangeOf(page), '1–50 / 80');
});

test('a list that is being read says so; a failed read shows the error with Try again; a list whose subject is gone says that and offers no retry', async (t) => {
  const page = mount(t, { hash: '#find/ids?item=noCode' });
  const name = L.title['ids.noCode'];
  page.srv.hold();
  await page.read();
  assert.equal(page.title().textContent, name, 'the list has its name before its answer');
  assert.equal(page.findRoot.querySelector('.fl-reading').textContent, L.reading, 'a slow list says that it is being read: it does not look empty');
  assert.equal(page.findRoot.querySelector('.fl-body').getAttribute('aria-busy'), 'true');
  assert.equal(page.live(), L.readingOf(name));
  assert.equal(page.act('home', page.findRoot).length, 1);
  assert.equal(page.all('.fl-empty', page.findRoot).length, 0);
  const busy = errorSample('the store is being written');
  page.srv.errors.set('find', { code: busy.body.error.code, message: busy.body.error.message, status: busy.status });
  await page.srv.free();
  let error = page.findRoot.querySelector('.error');
  assert.equal(error.dataset.code, 'STORE_BUSY', '423 as the other screens show it');
  assert.deepEqual(page.calls.failures, ['find STORE_BUSY'], 'the page is told, as by every other pane');
  assert.equal(page.title().textContent, name);
  assert.equal(page.findRoot.querySelector('.fl-lead').textContent, L.failedLead);
  assert.equal(page.live(), L.failedLead);
  assert.equal(page.findRoot.querySelector('.fl-body').getAttribute('aria-busy'), 'false');
  assert.equal(page.act('retry', page.findRoot)[0].textContent, S.retry);
  assert.equal(page.act('home', page.findRoot).length, 1, 'the way to the start is there in every state');
  await settled();
  await settled();
  assert.equal(page.srv.finds().length, 1, 'nothing is read again by itself');
  page.srv.errors.set('find', { code: 'INTERNAL_ERROR', message: 'the page does not fit', status: 500 });
  await page.press(page.act('retry', page.findRoot)[0]);
  error = page.findRoot.querySelector('.error');
  assert.equal(error.dataset.code, 'INTERNAL_ERROR');
  assert.deepEqual(page.calls.failures, ['find STORE_BUSY', 'find INTERNAL_ERROR']);
  same(page.dom.document.activeElement, page.title(), 'the button went with its error box: the keyboard is on the heading');
  page.srv.errors.delete('find');
  await page.press(page.act('retry', page.findRoot)[0]);
  assert.equal(total(page), L.total.nodes(140));
  assert.equal(page.rows().length, PAGE);
  assert.equal(page.all('.error', page.findRoot).length, 0);
  same(page.dom.document.activeElement, page.title());
  assert.equal(page.srv.finds().length, 3);
  // What the list is about is not in the model: 404 for a rule and for a document, 400 for a ChangeSet and for a broken record.
  const gone = async (hash, code, message, said) => {
    await page.open(hash);
    const box = page.findRoot.querySelector('.fl-start.gone');
    assert.equal(box.querySelector('.fl-lead').textContent, L.gone[code], hash);
    assert.equal(box.querySelector('.note').textContent, `${code} ${message}`, 'with the server\'s own words');
    assert.equal(page.act('retry', page.findRoot).length, 0, 'asking again would give the same answer');
    assert.equal(page.act('home', page.findRoot).length, 1);
    assert.equal(page.all('.error', page.findRoot).length, 0);
    assert.equal(subject(page).textContent, said, 'the list still says what it was asked about');
    assert.equal(page.live(), L.gone[code]);
  };
  await gone('#find/files?rule=n_nobody_here', 'NOT_FOUND', errorSample('a rule the model does not have').body.error.message, `${L.subject.rule} n_nobody_here`);
  await gone('#find/ids?item=document&file=f_nobody', 'NOT_FOUND', 'unknown file f_nobody', `${L.subject.document} f_nobody`);
  await gone('#find/ids?item=change&change=cs_nobody_here', 'UNKNOWN_CHANGESET', errorSample('a ChangeSet the store does not have').body.error.message, `${L.subject.change} cs_nobody_here`);
  page.srv.errors.set('#find/files?rule=n_rule_000', { code: 'BROKEN_RECORD', message: 'node n_rule_000 cannot be read', status: 400 });
  await gone('#find/files?rule=n_rule_000', 'BROKEN_RECORD', 'node n_rule_000 cannot be read', `${L.subject.rule} n_rule_000`);
  assert.deepEqual(page.calls.failures, ['find STORE_BUSY', 'find INTERNAL_ERROR'], 'none of these is a failed pane');
  page.done();
});

test('a list the server refuses as none is "no such list" with the server\'s words: a "none" number the project\'s cells do not have', async (t) => {
  const page = await list(t, '#find/nodes?row=L3&col=implements&mark=none', { home: L6_ONLY });
  assert.equal(page.title().textContent, L.none);
  assert.equal(page.findRoot.querySelector('.fl-start.none .note').textContent, `INVALID_INPUT ${errorSample('a none number the cell does not have').body.error.message}`);
  assert.equal(page.srv.finds().length, 1, 'the address held to the fixed lists; only the server knows which layers this project expects code of');
  assert.equal(page.nav.read(), '#find/nodes?row=L3&col=implements&mark=none');
  assert.deepEqual(page.calls.failures, []);
  assert.equal(page.act('retry', page.findRoot).length, 0);
  assert.equal(page.act('home', page.findRoot).length, 1);
  page.done();
});

test('an empty list is an answer, not an error: it says in words that it is empty and keeps its choices', async (t) => {
  const page = await list(t, '#find/gaps?gap=missing');
  assert.equal(total(page), L.total.nodes(0));
  assert.equal(page.findRoot.querySelector('.fl-empty').textContent, L.empty);
  assert.equal(page.all('.fl-rows', page.findRoot).length, 0);
  assert.equal(page.all('.error', page.findRoot).length, 0);
  assert.equal(page.all('.fl-pager', page.findRoot).length, 0);
  assert.equal(page.live(), L.openedEmpty(L.title['gaps.missing']));
  assert.deepEqual(page.calls.failures, []);
  assert.equal(page.act('choice', page.findRoot).length, 5, 'the other gaps are a press away');
  assert.equal(page.all('.fl-cli', page.findRoot).length, 1);
  page.done();
});

test('a late answer of a list never acts: the answer for a list, a page or a choice the person has left is dropped, and one that arrives behind the start takes nothing', async (t) => {
  const page = await start(t, { home: bigHome() });
  page.srv.hold();
  // A list, then another before the first has answered.
  await page.press(page.at('hm-num', 'L5/head/nodes'));
  assert.equal(page.title().textContent, L.title['nodes.layer']);
  assert.equal(subject(page).textContent, L.subject.layer(layerName('L5')), 'the list says what it is before its answer');
  await page.open('#find/workflows');
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(0); // the Nodes of L5 arrive, late
  assert.equal(page.title().textContent, L.title['workflows.all']);
  assert.equal(page.rows().length, 0);
  assert.equal(page.findRoot.querySelector('.fl-body').getAttribute('aria-busy'), 'true', 'the list asked for last is still being read');
  await page.srv.release(0);
  assert.equal(total(page), L.total.nodes(5));
  // A page, and Back before it has answered.
  await page.open('#find/nodes?row=L6');
  await page.srv.release(0);
  await page.press(page.act('next', page.findRoot)[0]);
  await page.back();
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(0); // the second page arrives, late
  assert.equal(page.rows().length, 0);
  await page.srv.release(0);
  assert.equal(rangeOf(page), '1–50 / 171');
  assert.equal(keysOf(page)[0], 'FEAT-000');
  // A choice, and Back before it has answered; the list that is shown answers first.
  await page.press(page.at('choice', 'L5', page.findRoot));
  await page.back();
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(1);
  assert.equal(total(page), L.total.nodes(171));
  await page.srv.release(0); // the choice arrives, late
  assert.equal(total(page), L.total.nodes(171), 'the late answer is dropped');
  assert.equal(subject(page).textContent, L.subject.layer(layerName('L6')));
  assert.equal(page.nav.read(), '#find/nodes?row=L6');
  // The person goes to the start while a page is read: its answer is kept for the list and takes nothing now.
  await page.press(page.act('next', page.findRoot)[0]);
  await page.press(page.act('home', page.findRoot)[0]);
  const heading = page.focusRoot.querySelector('.fx-start [data-act=title]');
  same(page.dom.document.activeElement, heading);
  await page.srv.free();
  same(page.dom.document.activeElement, heading, 'the keyboard stays on the start');
  assert.equal(page.calls.center, 'focus');
  assert.equal(page.nav.read(), '#focus');
  const asked = page.srv.finds().length;
  await page.back();
  assert.equal(rangeOf(page), '51–100 / 171', 'the list shows the page that came meanwhile');
  assert.equal(page.srv.finds().length, asked, 'without asking again');
  assert.deepEqual(page.calls.failures, []);
  page.done();
});

test('a late failure of a list never acts either: the list asked for last stays, and the page is told of nothing', async (t) => {
  const page = await list(t, '#find/workflows');
  page.srv.hold();
  await page.open('#find/gaps');
  await page.open('#find/features');
  page.srv.errors.set('#find/gaps', { code: 'INTERNAL_ERROR', message: 'the list of the gaps broke', status: 500 });
  await page.srv.release(0); // the gaps fail, late
  assert.equal(page.title().textContent, L.title['features.all']);
  assert.equal(page.all('.error', page.findRoot).length, 0);
  assert.equal(page.findRoot.querySelector('.fl-body').getAttribute('aria-busy'), 'true', 'the list asked for last is still being read');
  assert.deepEqual(page.calls.failures, []);
  await page.srv.release(0);
  assert.equal(total(page), L.total.nodes(10));
  page.done();
});

test('Back and Forward walk between Home, lists, their pages and Nodes as they were opened; a list comes back at its page and where it was scrolled', async (t) => {
  const page = await start(t, { home: bigHome() });
  const rows = page.findRoot.querySelector('.fl-body');
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  rows.scrollTop = 240;
  await rows.fire('scroll');
  rows.scrollTop = 300;
  await rows.fire('scroll');
  assert.equal(page.calls.later.length, 1, 'the scroll is written once it has come to rest, not with every step of it');
  assert.equal(page.nav.state(), null);
  page.rest();
  assert.deepEqual(page.nav.state(), { find: { scroll: 300 } }, 'into the entry of the list');
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(rows.scrollTop, 0, 'a page that is opened starts at its top');
  rows.scrollTop = 120;
  await page.press(page.at('row', '3', page.findRoot));
  assert.deepEqual(page.nav.hashes(), ['', '#find/nodes?row=L6', '#find/nodes?row=L6&offset=50', '#focus/node/n_l6_053']);
  assert.deepEqual(page.nav.entries.map((entry) => entry.state && entry.state.find), [null, { scroll: 300 }, { scroll: 120 }, undefined], 'a page that is left keeps its scroll in its entry');
  const asked = page.srv.finds().length;
  await page.back();
  assert.equal(page.calls.center, 'find');
  assert.equal(rangeOf(page), '51–100 / 171');
  assert.equal(rows.scrollTop, 120, 'Back from the Node: the page, at the row that was pressed');
  assert.equal(page.srv.finds().length, asked, 'the page that is still drawn is not asked for again');
  await page.back();
  assert.equal(rangeOf(page), '1–50 / 171');
  assert.equal(page.srv.finds().length, asked + 1, 'the page before it is read again: the screen holds one page');
  assert.equal(rows.scrollTop, 300, 'and is scrolled to where it was left');
  await page.back();
  assert.equal(page.calls.center, 'focus');
  assert.equal(page.all('td.hm-cell').length, CELLS, 'Home');
  assert.equal(page.srv.homes(), 1);
  await page.back(1);
  assert.equal(page.calls.center, 'find');
  assert.equal(rangeOf(page), '1–50 / 171');
  assert.equal(rows.scrollTop, 300);
  assert.equal(page.srv.finds().length, asked + 1);
  await page.back(1);
  assert.equal(rangeOf(page), '51–100 / 171');
  assert.equal(rows.scrollTop, 120);
  await page.back(1);
  assert.equal(page.calls.center, 'focus');
  assert.equal(page.focus.target, 'n_l6_053');
  assert.equal(page.nav.entries.length, 4, 'walking the history adds nothing to it');
  page.done();
});

test('a page loaded on the entry of a list shows that page where it was scrolled; an address typed in another order is the same list, written in the contract\'s order', async (t) => {
  const page = mount(t, { hash: '#find/nodes?offset=50&row=L6', home: bigHome() });
  page.nav.replace(page.nav.read(), { find: { scroll: 180 } });
  await page.read();
  assert.equal(rangeOf(page), '51–100 / 171');
  assert.equal(page.findRoot.querySelector('.fl-body').scrollTop, 180);
  assert.deepEqual(page.nav.entries, [{ hash: '#find/nodes?row=L6&offset=50', state: { find: { scroll: 180 } } }], 'the same entry, with what it kept');
  assert.equal(page.srv.finds().length, 1);
  page.done();
});

test('the keyboard goes with what was pressed: to the heading of the list a number, a choice or a page opened, to the heading of the Node a row opened, and to the heading of the start', async (t) => {
  const page = await start(t, { home: bigHome() });
  const active = () => page.dom.document.activeElement;
  const startTitle = () => page.focusRoot.querySelector('.fx-start [data-act=title]');
  await page.press(page.at('hm-num', 'L6/head/nodes'));
  flushFocus();
  same(active(), page.title(), 'a number of Home: the heading of its list');
  assert.equal(page.title().getAttribute('tabindex'), '-1');
  await page.press(page.at('choice', 'L5', page.findRoot));
  flushFocus();
  same(active(), page.title(), 'a choice');
  await page.press(page.at('choice', 'L6', page.findRoot));
  await page.press(page.act('next', page.findRoot)[0]);
  flushFocus();
  same(active(), page.title(), 'a page');
  await page.press(page.at('row', '0', page.findRoot));
  flushFocus();
  same(active(), page.focusRoot.querySelector('[data-act=title]'), 'a row: the heading of its Node');
  // Back and Forward of the browser with the keyboard in the screen that is hidden now: the heading of the one that is shown.
  await page.back();
  flushFocus();
  same(active(), page.title(), 'Back to the list');
  await page.press(page.act('home', page.findRoot)[0]);
  flushFocus();
  same(active(), startTitle(), '"‹ Start": the heading of the start');
  await page.back();
  flushFocus();
  same(active(), page.title());
  await page.back(1);
  flushFocus();
  same(active(), startTitle(), 'Forward to the start');
  // A keyboard that is somewhere else on the page stays there.
  const outside = page.dom.el('input');
  page.dom.document.body.append(outside);
  outside.focus();
  await page.back();
  flushFocus();
  same(active(), outside);
  page.find.open({ kind: 'workflows' });
  await settled();
  flushFocus();
  same(active(), outside, 'a list opened while the keyboard is in a field elsewhere does not take it');
  assert.equal(keyboardToCenter(page.focusRoot, page.findRoot), false);
  page.done();
});

test('behind another tab a list reads nothing: "model changed" there marks it, and the list is read when its tab is shown again, at its page', async (t) => {
  const page = await list(t, '#find/nodes?row=L6&offset=50', { home: bigHome() });
  page.find.keep(); // app.mjs setView: another tab opens
  page.calls.view = 'overview';
  page.find.reload();
  await settled();
  assert.equal(page.srv.finds().length, 1, 'nothing is read behind another tab');
  page.calls.view = 'focus';
  page.find.show(); // the tab's button: the tab comes back with its list
  await settled();
  assert.equal(page.srv.finds().length, 2);
  assert.deepEqual(page.srv.last().params, { kind: 'nodes', row: 'L6', offset: 50, limit: PAGE });
  assert.equal(rangeOf(page), '51–100 / 171');
  page.find.show();
  await settled();
  assert.equal(page.srv.finds().length, 2, 'showing it again asks for nothing');
  // The tab's button writes the list's address and what its entry keeps, by the page's one rule.
  const nav = fakeNav('#overview');
  page.findRoot.querySelector('.fl-body').scrollTop = 90;
  page.find.keep();
  writeTabEntry('focus', { center: 'find', focus: page.focus, find: page.find }, nav);
  assert.deepEqual(nav.entries.at(-1), { hash: '#find/nodes?row=L6&offset=50', state: { find: { scroll: 90 } } });
  writeTabEntry('focus', { center: 'find', focus: page.focus, find: page.find }, nav);
  assert.equal(nav.entries.length, 2, 'the address is in the bar already: nothing is added');
  page.done();
});

test('a list that is read again behind another tab comes back where it was left: at the place kept when the tab was left, not at the 0 a list that is not displayed reports', async (t) => {
  const page = await list(t, '#find/nodes?row=L6', { home: bigHome() });
  const rows = page.findRoot.querySelector('.fl-body');
  rows.scrollTop = 500;
  page.find.keep(); // app.mjs setView: another tab opens, and the list keeps its place
  page.calls.view = 'review';
  rows.scrollTop = 0; // what a browser reports for a list that is not displayed
  page.find.reload(); // a write of the Review tab, or "model changed" pressed there
  await settled();
  assert.equal(page.srv.finds().length, 1, 'nothing is read behind the other tab');
  page.calls.view = 'focus';
  page.find.show(); // the tab's button
  await settled();
  assert.equal(page.srv.finds().length, 2, 'the list is read again');
  assert.equal(rows.scrollTop, 500, 'and stands where it was left');
  assert.deepEqual(page.find.entry, { find: { scroll: 500 } }, 'which is what its history entry keeps');
  // On screen the place is the one the list is scrolled to now.
  rows.scrollTop = 220;
  page.find.reload(); // "model changed" with the list on screen
  rows.scrollTop = 0; // the rows are taken out while the list is read
  await settled();
  assert.equal(page.srv.finds().length, 3);
  assert.equal(rows.scrollTop, 220);
  page.done();
});

test('a list or a page that was never on screen, read again behind another tab, starts at its top: the place of the list that was left is not its place', async (t) => {
  for (const [next, left] of [[{ kind: 'rules' }, 500], [{ kind: 'nodes', row: 'L6', offset: 50 }, 1800]]) {
    const page = await list(t, '#find/nodes?row=L6', { home: bigHome() });
    const rows = page.findRoot.querySelector('.fl-body');
    rows.scrollTop = left;
    page.srv.hold();
    page.find.open(next); // another list, or the pager's next page: its answer is on its way
    await settled();
    page.find.keep(); // another tab opens before the answer came
    page.calls.view = 'review';
    rows.scrollTop = 0;
    page.find.reload(); // a write of the Review tab, or "model changed" pressed there
    await page.srv.free(); // the answer that was on its way is dropped
    page.calls.view = 'focus';
    page.find.show();
    await settled();
    assert.equal(page.find.state, 'shown');
    assert.equal(page.find.query.kind, next.kind);
    assert.equal(rows.scrollTop, 0, `the list after the one left at ${left}`);
    page.done();
  }
});

test('an answer of Home or of a list that does not name its snapshot is drawn all the same: it tells the page of no snapshot and nothing fails', async (t) => {
  const page = await start(t, { home: bigHome() });
  const failures = [];
  const caught = (reason) => failures.push(reason);
  process.on('unhandledRejection', caught);
  t.after(() => process.removeListener('unhandledRejection', caught));
  page.srv.raw = true; // the stand-in hands the answer on as it is
  const home = bigHome();
  delete home.gui;
  page.srv.home = home;
  page.calls.view = 'review';
  page.home.reload();
  page.calls.view = 'focus';
  page.focus.show();
  await settled();
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(page.home.state, 'shown');
  assert.equal(page.at('hm-num', 'L6/head/nodes').textContent, '171');
  assert.equal(page.changed.hidden, true, 'no snapshot was named, so "model changed" stays dark');
  assert.deepEqual(failures.map(String), []);
  assert.deepEqual(page.srv.faults, ['the answer lacks "gui", which every sample has'], 'the one thing the contract misses in this answer is the part the test took out');
  page.srv.faults.length = 0;
  await page.open('#find/rules'); // the stand-in makes a list's answer from its Home: it names no snapshot either
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(page.find.state, 'shown');
  assert.equal(page.findRoot.querySelectorAll('.fl-row').length > 0, true, 'the rows of the list are drawn');
  assert.equal(page.changed.hidden, true);
  assert.deepEqual(failures.map(String), []);
  assert.deepEqual(page.srv.faults, ['gui is undefined; the samples have object'], 'and so for the list');
});

// --- the rules of the whole page ------------------------------------------------------------------------
test('status is told by a symbol, a pattern and a word, never by a colour: no class a status colour could hang on, and the rules of these screens colour a layer only', async (t) => {
  const page = await start(t, { home: bigHome() });
  const classes = () => { for (const el of page.all('*')) assert.doesNotMatch(el.className, /\b(ok|warn|err|confirmed|suggested)\b/, `${el.localName}.${el.className}`); };
  classes();
  for (const hash of ['#find/nodes?row=L6&col=implements&mark=suggested', '#find/rules', '#find/files?rule=n_rule_000&judgement=deviates', '#find/suggested', '#find/gaps', '#find/broken',
    '#find/features?code=unconfirmed', '#find/ids?item=quality', '#find/nodes?row=L9', '#find/files?rule=n_nobody_here']) {
    await page.open(hash);
    classes();
  }
  const source = here('../find.mjs');
  assert.doesNotMatch(source, /--status|status-(ok|warn|err)|classList\.(add|toggle)\(/, 'find.mjs names no status colour');
  const css = here('../app.css');
  const block = css.slice(css.indexOf('/* Home and the lists (find.mjs)')).replace(/\/\*[\s\S]*?\*\//g, '');
  assert.ok(block.length > 2000);
  assert.doesNotMatch(block, /--status|animation|transition|@keyframes/, 'its rules use no status colour and nothing moves');
  assert.doesNotMatch(block, /#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\b(red|green|orange|yellow|crimson|tomato)\b/, 'and no colour of their own');
  const tokens = new Set([...block.matchAll(/var\((--[\w-]+)/g)].map((found) => found[1]));
  // Colours: the layer's and the neutral ones. Type sizes and radii are the page's scale tokens, not colours.
  const allowed = ['--lc', '--c', '--ct', '--n', '--fg', '--fg-2', '--fg-3', '--surface', '--surface-2', '--line', '--line-2', '--accent', '--accent-text', '--bg', '--mono',
    '--fs-xs', '--fs-sm', '--fs-md', '--fs-lg', '--fs-xl', '--fs-2xl', '--r-sm', '--r-md', '--r-lg'];
  assert.deepEqual([...tokens].filter((name) => !allowed.includes(name)), [], 'the layer\'s colour (--lc, --c, --ct) and the neutral ones of the page');
  // The parts of a bar differ by pattern: each has a rule of its own, and the three patterns are not one.
  const pattern = (name) => (block.match(new RegExp(`\\.hm-seg\\.${name} \\{ background: ([^}]*)\\}`)) || [])[1];
  assert.ok(pattern('solid') && pattern('dotted') && pattern('hatch'));
  assert.equal(new Set([pattern('solid'), pattern('dotted'), pattern('hatch')]).size, 3);
  assert.equal(pattern('open'), undefined, 'the part of the Nodes without a connection is the empty bar');
  page.done();
});

test('the matrix scrolls sideways in its own box, never the page: the box holds what only a screen reader reads, the row heads stay in view, and a narrow cell names its column', async (t) => {
  const css = here('../app.css');
  const block = css.slice(css.indexOf('/* Home and the lists (find.mjs)')).replace(/\/\*[\s\S]*?\*\//g, '');
  assert.match(block, /\.hm-scroll \{ position: relative; overflow-x: auto;/, 'a name placed absolutely for a screen reader stays inside the box and does not widen the page');
  assert.match(block, /\.hm-corner, \.hm-rowhead \{ position: sticky; left: 0;/);
  // A number the arrow keys bring into view stops clear of the row heads (150 px, 124 px in a narrow centre)
  // and of the box's edge, with 4 px for its focus ring.
  assert.match(block, /\.hm-corner, \.hm-rowhead \{ position: sticky; left: 0; z-index: 1; width: 150px;/);
  assert.match(block, /\.hm-scroll \{[^}]* scroll-padding: 0 4px 0 154px; \}/);
  assert.match(block, /@container \(max-width: 719px\) \{\s*\.hm-corner, \.hm-rowhead \{ width: 124px; min-width: 124px; \}[\s\S]*\.hm-scroll \{ scroll-padding-left: 128px; \}/);
  assert.match(block, /\.hm-cell::before \{ display: none; content: attr\(data-col\);/);
  assert.match(block, /@container \(max-width: 719px\) \{[\s\S]*\.hm-cell::before \{ display: block; \}/, 'in a narrow centre the column heads scroll away: each cell says its column');
  const page = await start(t);
  const box = page.focusRoot.querySelector('.hm-scroll');
  assert.deepEqual([box.getAttribute('role'), box.getAttribute('aria-label')], ['group', H.matrix]);
  assert.equal(box.querySelector('table.hm-matrix caption').className, 'sr-only');
  assert.deepEqual(td(page, 'L6', 'implements').dataset.col, S.focus.relation.implements, 'the column in the words of its head');
  assert.deepEqual(td(page, 'L6', 'L2').dataset.col, 'L2');
  page.done();
});

test('nothing on these screens holds a locator, a line number or file content, also when an answer carries them', async (t) => {
  const page = mount(t, { hash: '#find/files?rule=n_rule_000', home: bigHome() });
  page.srv.raw = true; // the answers reach the page as they are: a field the contract does not have could be read
  const plant = (answer) => {
    for (const row of answer.result.rows) {
      Object.assign(row, { locator: 'PLANTED-LOCATOR:12-48', line: 4711, lines: [4711, 4712], content: 'PLANTED-CONTENT', sourceLocator: { startLine: 4711, endLine: 4712 } });
      for (const binding of row.bindings || []) Object.assign(binding, { locator: 'PLANTED-LOCATOR:7', line: 4711 });
      if (row.why && row.why.via) Object.assign(row.why.via, { locator: 'PLANTED-LOCATOR:9', line: 4711, reason: 'PLANTED-REASON' });
    }
    return answer;
  };
  const hashes = ['#find/files?rule=n_rule_000', '#find/nodes?row=L6&col=implements&mark=confirmed', '#find/nodes?row=L3&col=L2&mark=confirmed', '#find/rules', '#find/broken', '#find/suggested',
    '#find/gaps', '#find/ids?item=quality', '#find/features'];
  for (const hash of hashes) {
    page.srv.fixed.set(hash, plant(await page.srv.request('/api/find', { params: requestOf(parseFindAddress(hash)) })));
    await page.open(hash);
    assert.ok(page.rows().length > 0, hash);
    assert.doesNotMatch(everything(page.dom.document.body), /PLANTED|4711|locator/i, hash);
  }
  assert.ok(page.srv.faults.length > 0 && page.srv.faults.every((fault) => /locator|line|content|reason/i.test(fault)), 'the stand-in saw the planted fields, and nothing else was wrong');
  const source = here('../find.mjs').replace(/\/\/[^\n]*/g, '');
  // The one reason it reads is the trigger's of a ChangeSet row (the list `changes`, as `inspan log` lists it), never an Edge's.
  assert.doesNotMatch(source, /\.(locator|line|lines|startLine|endLine|content|byteHash|sourceLocator)\b|(?<!\.trigger)\.reason\b/, 'find.mjs reads no such field');
});

test('find.mjs only reads: two GET routes, no write, no storage, no markup made from text', () => {
  const source = here('../find.mjs');
  assert.deepEqual([...new Set([...source.matchAll(/'(\/api\/[^']*)'/g)].map((found) => found[1]))].sort(), ['/api/find', '/api/home']);
  assert.doesNotMatch(source, /method:|'POST'|'PUT'|'DELETE'|apply_changeset|apply_erasure|approve_request|recover_transaction|recover_erasure/);
  assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB|document\.cookie/, 'no storage key');
  assert.doesNotMatch(source, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function/);
  assert.doesNotMatch(source, /decodeURI|unescape\(/, 'an address is read as the text it is');
  assert.doesNotMatch(source, /setInterval|requestAnimationFrame|\.animate\(/, 'nothing moves and nothing polls');
});

test('the page mounts Home in the start and the lists as a centre of the Connections tab, and serves the module', () => {
  const app = here('../app.mjs');
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  const has = (text, piece, why) => assert.ok(text.includes(piece), why || piece);
  assert.match(here('../index.html'), /<div id="focus-screen"><\/div>\n\s*<div id="find-screen" hidden><\/div>/, 'the list screen stands beside the Connections screen, hidden until a list opens');
  assert.match(readFileSync(new URL('../../server.py', import.meta.url), 'utf8'), /\n {4}'find\.mjs': 'text\/javascript; charset=utf-8',\n/, 'the server serves the module');
  has(fn('showCenter'), "['#focus-screen', one], ['#find-screen', center === 'find']", 'one centre is on screen');
  has(fn('readHash'), "if (to.center === 'find') {\n    setView('focus', { push: false, center: 'find' });\n    find.openRoute(location.hash);\n    setMobileTab('center');\n"
    + "    keyboardToCenter($('#focus-screen'), $('#find-screen'));\n    return;\n  }", 'an address of a list: the Connections tab with the list screen, which reads the address itself');
  has(fn('showFocusRoute'), "setMobileTab('center'); // a narrow window shows the screen the address names, not the details beside it\n  keyboardToCenter($('#find-screen'), $('#focus-screen'));");
  has(fn('readHash'), 'showFocusRoute(to.parts);', 'an address of the Connections screen');
  has(fn('setView'), "if (find && (view !== 'focus' || center !== 'find')) find.keep();", 'a list that is left keeps its scroll');
  has(fn('openList'), "if (state.view !== 'focus' || state.center !== 'find') setView('focus', { push: false, center: 'find' });\n  find.open(query);\n  setMobileTab('center');");
  has(fn('openHome'), "setView('focus', { push: false });\n  focus.home();\n  setMobileTab('center');");
  has(fn('openListNode'), "const shown = selectNode(nodeId, { entry });\n  keyboardToCenter($('#find-screen'), $('#focus-screen'));\n  return shown;");
  has(fn('showBrokenRecord'), "setShown(null, path);\n  if (detailsTakeKeyboard(document.activeElement, $('#find-screen'), browserNarrow())) detail.restoreFocus = true; // the row hides with the centre\n  setMobileTab('detail');\n  return detail.showBroken(path);", 'a broken record opens in the details by its file, and the list stays where it is');
  const again = fn('reloadAll');
  has(again, 'home.reload();');
  has(again, 'find.reload();');
  assert.ok(again.indexOf('await loadProject();') < again.indexOf('home.reload();') && again.indexOf('home.reload();') < again.indexOf('focus.reload();'),
    '"model changed": Home and the list are told before the start is drawn again, so that Home is read once');
  const begin = fn('start');
  for (const piece of ['home = new HomeScreen({', "within: $('#focus-screen'),", "isOpen: () => addressed && state.view === 'focus' && state.center === 'focus',", 'openList,',
    'home: () => home.element(),',
    "find = new FindScreen($('#find-screen'), {", "isOpen: () => state.view === 'focus' && state.center === 'find',", 'openHome,', 'openNode: openListNode,', 'openBroken: showBrokenRecord,',
    'onFailure: (error) => paneFailed(error, status),', 'toast,']) has(begin, piece);
  assert.equal(begin.split('onSnapshot: (hash) => status.saw(hash),').length, 4, 'Home, the lists and the Connections screen tell the status monitor the snapshot of every answer they take');
  assert.match(begin, /\n {2}addressed = true;[^\n]*\n {2}const landing = /, 'Home may be asked for once the page reads its first address');
  assert.equal(app.split('new HomeScreen(').length, 2);
  assert.equal(app.split('new FindScreen(').length, 2);
  assert.doesNotMatch(app, /openCard|openOverviewCard/, 'a launcher opens a list, never a card of the Overview tab');
});

test('the slow background read of the page waits for what the centre draws first: the list, or the Node and then Home when Home is being read', async () => {
  const order = [];
  let homeHere;
  const home = { asking: {}, first: new Promise((resolve) => { homeHere = resolve; }) };
  const waited = firstOfCenter('focus', { focus: { first: Promise.resolve() }, home, find: { first: 'list' } }).then(() => order.push('drawn'));
  await settled();
  assert.deepEqual(order, [], 'Home is on its way: the read waits for it');
  homeHere();
  await waited;
  assert.deepEqual(order, ['drawn']);
  // A Node on the screen: Home is not being read, and nothing waits for it.
  await firstOfCenter('focus', { focus: { first: Promise.resolve() }, home: { asking: null, first: new Promise(() => {}) }, find: { first: 'list' } });
  assert.equal(firstOfCenter('find', { focus: {}, home, find: { first: 'list' } }), 'list');
});
