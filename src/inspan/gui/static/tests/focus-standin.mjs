// The stand-ins the Connections tab's tests share: a small model whose answers are built as the contract
// says (focus-contract.json), a server that answers from it and holds the page to that contract, the
// browser's address and history, and the screen mounted on the stand-in DOM. The reach of every Node of
// the model (its ladders and their lists), the scope of a rule and the screen of a file are
// lens-standin.mjs's, held to lens-contract.json; where a Node came from (the card's two lines, the Source
// lens, the number of its history) and the screens of a document, an input batch and a ChangeSet are
// source-standin.mjs's, held to source-contract.json.
import assert from 'node:assert/strict';

import { FocusScreen } from '../focus.mjs';
import { folderGroups } from '../groups.mjs';
import { defaultLens } from '../wiring.mjs';
import { installDom, settled } from './fake-dom.mjs';
import { CONTRACT, answerFaults, byCodePoint, errorSample, idOf, requestFaults, routeOf, sample, strict } from './focus-contract.mjs';
import { idOf as reachIdOf, routeOf as lensRouteOf, sample as lensSample } from './lens-contract.mjs';
import { USUAL, focusLensAnswer, isFocusLens, isReach, reachAnswer, reachModel, sampleLens, unscopedOf } from './lens-standin.mjs';
import { routeOf as sourceRouteOf } from './source-contract.mjs';
import { isSource, sourceAnswer, sourceIdOf, sourceModel } from './source-standin.mjs';

// Every answer starts as a copy of a sample of focus-contract.json, the file the real routes are held to
// (tests/test_gui_focus.py): a field the server gains is here at once, one it renames or drops fails
// the tests that still build or read the old one.
export const WHOLE = sample('node', 'a Node with neighbours on both sides and code'); // UX-011
export const ALONE = sample('node', 'a Node that nothing touches'); // FEAT-020
export const SUGGESTED = sample('node', 'a Node that has suggested connections only and code on a stale file'); // API-004
export const CUT = sample('node', 'an answer that was cut to stay within the cap'); // BIZ-001
export const ROWLESS = sample('node', 'an answer that kept every text and gave up rows'); // GLO-001
const NODE_PAGE = sample('group', 'the rows of a layer group');
const FILE_PAGE = sample('group', 'the bindings of a code group');
const NODE_GROUP = WHOLE.result.down.find((group) => group.kind === 'nodes');
const FILE_GROUP = WHOLE.result.down.find((group) => group.kind === 'files');
const CODE = CONTRACT.values.codeRelations;
export const like = (part, fields) => ({ ...structuredClone(part), ...fields });
const pad = (n) => String(n).padStart(3, '0');

// Rows of one group of Nodes as the group route gives them: the confirmed ones, then the suggested ones, by key.
export function nodeRows(layer, type, confirmed, suggested, name = layer) {
  return Array.from({ length: confirmed + suggested }, (_, at) => like(NODE_PAGE.result.rows[0], { id: `n_${name}_${pad(at)}`, key: `${name}-${pad(at)}`,
    title: `Node ${at} of ${name}`, layer, type, status: at < confirmed ? 'confirmed' : 'suggested', edgeId: `e_${name}_${pad(at)}` }));
}

// Bindings of one relation: `files` files in each of `folders` folders under `root`, every `nth` one
// suggested, each of its whole Node (`nodePath` null), in the order of the contract (status, path, unit,
// id; the nodePath, which comes after them, is the same in every row).
export function bindings(relation, root, folders, files, nth = 0) {
  const rows = [];
  for (let folder = 0; folder < folders; folder += 1) {
    for (let file = 0; file < files; file += 1) {
      const at = rows.length;
      rows.push(like(FILE_PAGE.result.files[0], { id: `a_${relation}_${pad(at)}`, path: `${root}/f${String(folder).padStart(2, '0')}/file${file}.py`, unit: at % 3 ? null : `unit_${at}`,
        relation, status: nth && at % nth === 0 ? 'suggested' : 'confirmed', condition: null, nodePath: null }));
    }
  }
  const rank = (row) => [String(CONTRACT.values.statuses.indexOf(row.status)), row.path, row.unit === null ? '' : `1${row.unit}`, row.id];
  return rows.sort((a, b) => rank(a).map((part, i) => byCodePoint(part, rank(b)[i])).find((difference) => difference) || 0);
}

// One Node of the model: its first answer and the whole rows of its groups, both made from the same
// lists as the server makes them. `up` and `down` are {group key: rows}.
export function entryOf({ target, up = {}, down = {}, expects = { implements: false, verifies: false }, missing = [], flags = {}, cut = null }) {
  const most = cut ? cut.rows : CONTRACT.values.rows;
  const group = (key, all) => {
    const confirmed = all.filter((row) => row.status === 'confirmed').length;
    const common = { key, total: all.length, confirmed, suggested: all.length - confirmed, line: confirmed ? 'solid' : 'dotted' };
    if (CODE.includes(key)) {
      return like(FILE_GROUP, { ...common, files: new Set(all.map((row) => row.path)).size,
        folders: folderGroups(all, most).map(({ path, files, confirmed: c, suggested: s, rest }) => ({ path, files, confirmed: c, suggested: s, rest })) });
    }
    const types = {};
    for (const row of all) types[row.type] = (types[row.type] || 0) + 1;
    return like(NODE_GROUP, { ...common, types, review: common.suggested, rows: all.slice(0, most).map(({ edgeId, ...row }) => row) });
  };
  const side = (name, groups) => CONTRACT.values.groups[name].filter((key) => groups[key] && groups[key].length).map((key) => group(key, groups[key]));
  const result = like(WHOLE.result, { target: like(WHOLE.result.target, target), up: side('up', up), down: side('down', down), cut });
  const count = (relation) => {
    const found = result.down.find((entry) => entry.key === relation);
    return { confirmed: found ? found.confirmed : 0, suggested: found ? found.suggested : 0 };
  };
  const edges = [...result.up, ...result.down].filter((entry) => entry.kind === 'nodes');
  result.verdict = like(WHOLE.result.verdict, { bindings: Object.fromEntries(CONTRACT.values.verdictRelations.map((relation) => [relation, count(relation)])),
    suggestedOnly: false, isolated: !edges.length, expects, missing, conditioned: 0, ...flags });
  if (!('disputed' in flags)) delete result.verdict.disputed; // the server sends it only when an open conflict names the Node
  result.review = { address: CONTRACT.values.addresses.review.replace('{id}', target.id), suggested: edges.reduce((sum, entry) => sum + entry.review, 0) };
  result.left = Object.fromEntries(Object.keys(WHOLE.result.left).map((name) => [name, 0]));
  const pages = {};
  for (const [name, groups] of [['up', up], ['down', down]]) for (const [key, rows] of Object.entries(groups)) pages[`${name}/${key}`] = rows;
  return { answer: { result, gui: structuredClone(WHOLE.gui) }, pages };
}

// A sample of the contract as a Node of the model: its answer as it stands, and whole rows for its groups.
function entryOfSample(answer, pages = {}) {
  const made = {};
  for (const side of CONTRACT.values.sides) {
    for (const group of answer.result[side]) {
      made[`${side}/${group.key}`] = group.kind === 'nodes' ? group.rows.map((row) => ({ ...row, edgeId: `e_${row.id}` }))
        : group.folders.map((row, at) => like(FILE_PAGE.result.files[0], { id: `a_${group.key}_${at}`, path: row.path, unit: null, relation: group.key,
          status: row.confirmed ? 'confirmed' : 'suggested', condition: null, nodePath: null }));
    }
  }
  return { answer, pages: { ...made, ...pages } };
}

export const FULL_ID = 'n_full';
const target = (id, key, title, layer) => ({ id, key, title, layer, type: 'requirement', lifecycle: 'approved', standing: 'confirmed' });
const rowOf = (answer, type, status = 'confirmed') => { // the target of an answer as a row of another Node's group
  const { id, key, title, layer } = answer.result.target;
  return like(NODE_PAGE.result.rows[0], { id, key, title, layer, type, status, edgeId: `e_${id}_${type}` });
};

// The model: the five samples of the contract, a Node walked to from the first of them, and the
// largest answer the contract allows (8 groups on the left, 12 on the right, each with more rows than
// a closed group shows).
export function model() {
  const nodes = new Map();
  const put = (entry) => nodes.set(entry.answer.result.target.id, entry);
  put(entryOfSample(structuredClone(WHOLE), { 'down/L4': structuredClone(NODE_PAGE.result.rows), 'down/implements': structuredClone(FILE_PAGE.result.files) }));
  put(entryOfSample(structuredClone(ALONE)));
  put(entryOfSample(structuredClone(SUGGESTED)));
  put(entryOfSample(structuredClone(CUT), { 'down/L2': nodeRows('L2', 'depends_on', 40, 20, 'PRD'), 'down/implements': bindings('implements', 'backend/src', 32, 10, 15).slice(0, 313) }));
  put(entryOfSample(structuredClone(ROWLESS), { 'down/L3': nodeRows('L3', 'depends_on', 80, 0, 'UX') }));
  // API-001 rests on UX-011 and has code.
  put(entryOf({ target: target('n_api_order', 'API-001', '출고 지시 API', 'L4'), up: { L3: [rowOf(WHOLE, 'depends_on')] },
    down: { implements: bindings('implements', 'backend/order', 1, 3) }, expects: { implements: true, verifies: false } }));
  const up = Object.fromEntries(CONTRACT.values.layers.map((layer) => [layer, nodeRows(layer, 'depends_on', 5, 4, `U${layer[1]}`)]));
  up.related_to = nodeRows('L0', 'related_to', 0, 9, 'REL');
  const down = Object.fromEntries(CONTRACT.values.layers.map((layer) => [layer, nodeRows(layer, 'depends_on', 40, 20, `D${layer[1]}`)]));
  for (const relation of CODE) down[relation] = bindings(relation, `src/${relation}`, 10, 8, relation === 'follows' ? 1 : 7);
  put(entryOf({ target: target(FULL_ID, 'FULL-001', 'Everything at once', 'L3'), up, down, expects: { implements: true, verifies: true } }));
  // The Nodes the samples of rule Focus and file Focus name (lens-contract.json): the rules, the Node that
  // is no rule, and the Nodes bound to the sample files.
  for (const name of ['a rule with a file that deviates', 'a Node that is not a rule', 'a rule without a usable glob, in a model Core refuses']) {
    put(entryOf({ target: lensSample('rule', name).result.target }));
  }
  const bound = lensSample('file', 'a file with units, Nodes of two layers and two rules').result.groups.flatMap((group) => group.rows);
  for (const row of bound.filter((found, at) => bound.findIndex((other) => other.id === found.id) === at && !nodes.has(found.id))) {
    put(entryOf({ target: target(row.id, row.key, row.title, row.layer) }));
  }
  return nodes;
}

// The rules among the Nodes of the model: their ladders say `rule: true`, as the real server's do for a
// Node that declares appliesTo (the Rule scope lens shows for them).
export const RULE_IDS = ['n_rule_api', 'n_rule_prose'];

export const apiError = (code, message = '', status = 0) => Object.assign(new Error(message), { code, status });

// A server that answers from the model. Every request and every answer goes through the contract: a
// path, an argument or a value it does not name, and a field the page reads that no sample has, are
// kept in `faults` (a test ends with none). `hold()` makes the answers wait until a test lets them go,
// in the order it chooses; a request that was replaced is answered all the same, as a slow one is.
// The ladders (GET /api/focus/node/{id}/reach) are kept apart: in `reaches`, held by `holdReach()` and
// let go by `releaseReach()`, made by `ladders` (lens-standin.mjs reachModel), failed by
// `errors.set('<id>/reach/<dir>', ...)`. The requests of stage P4 (source-contract.json) are kept apart
// too: in `sources`, held by `holdSource()` and let go by `releaseSource()`, answered from `source`
// (source-standin.mjs sourceModel), failed by `errors.set('<id>/<route>', ...)` with the contract's name of
// the route (`<node id>/changes` for the number of a Node's history). `order` lists every request of every
// kind as it came. `pageCut` is the `cut` of every page of the group route (null: nothing cut).
export function server(nodes = model()) {
  const targetOf = (id) => (nodes.get(id) ? nodes.get(id).answer.result.target : null);
  const srv = { nodes, asked: [], faults: [], waiting: [], held: false, errors: new Map(), pageCut: null, reaches: [], reachWaiting: [], reachHeld: false, order: [],
    ladders: reachModel(targetOf), lens: sampleLens(), source: sourceModel(targetOf, WHOLE.gui.snapshotHash), sources: [], sourceWaiting: [], sourceHeld: false };
  for (const id of RULE_IDS) for (const dir of ['down', 'up']) if (nodes.has(id)) srv.ladders.set(nodes.get(id).answer.result.target, dir, { ...USUAL[dir], rule: true });
  srv.lens.makeRule = (id) => (nodes.has(id) ? unscopedOf(nodes.get(id).answer.result.target) : null); // any other Node of the model: no scope
  srv.holdReach = () => { srv.reachHeld = true; };
  srv.releaseReach = async (index = 0) => {
    const [found] = srv.reachWaiting.splice(index, 1);
    found.go();
    await settled();
  };
  srv.freeReach = async () => {
    srv.reachHeld = false;
    for (const found of srv.reachWaiting.splice(0)) found.go();
    await settled();
  };
  srv.ladderPaths = () => srv.reaches.map(({ path, params }) => `${path}?${new URLSearchParams(params)}`);
  srv.holdSource = () => { srv.sourceHeld = true; };
  srv.releaseSource = async (index = 0) => {
    const [found] = srv.sourceWaiting.splice(index, 1);
    found.go();
    await settled();
  };
  srv.freeSource = async () => {
    srv.sourceHeld = false;
    for (const found of srv.sourceWaiting.splice(0)) found.go();
    await settled();
  };
  srv.sourcePaths = () => srv.sources.map(({ path, params }) => (params ? `${path}?${new URLSearchParams(params)}` : path));
  srv.hold = () => { srv.held = true; };
  // Lets go the request that waits at `index` (default: the oldest); `free()` lets go all and stops holding.
  srv.release = async (index = 0) => {
    const [found] = srv.waiting.splice(index, 1);
    found.go();
    await settled();
  };
  srv.free = async () => {
    srv.held = false;
    for (const found of srv.waiting.splice(0)) found.go();
    await settled();
  };
  srv.paths = () => srv.asked.map(({ path, params }) => (params ? `${path}?${new URLSearchParams(params)}` : path));
  srv.request = async (path, { params } = {}) => {
    if (isSource(path, params)) {
      srv.sources.push(params ? { path, params } : { path });
      srv.order.push(params ? `${path}?${new URLSearchParams(params)}` : path);
      if (srv.sourceHeld) await new Promise((go) => { srv.sourceWaiting.push({ path, params, go }); });
      const fail = srv.errors.get(`${sourceIdOf(path, params)}/${sourceRouteOf(path, params || {})}`);
      if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
      return sourceAnswer(srv.source, path, params, (...sentences) => srv.faults.push(...sentences));
    }
    if (isFocusLens(path, params)) { // rule Focus and file Focus: held and failed as the Node routes are (errors: '<id>/rule', '<id>/file', '<id>/fileGroup')
      srv.order.push(params ? `${path}?${new URLSearchParams(params)}` : path);
      srv.asked.push(params ? { path, params } : { path });
      if (srv.held) await new Promise((go) => { srv.waiting.push({ path, params, go }); });
      const fail = srv.errors.get(`${reachIdOf(path)}/${lensRouteOf(path, params || {})}`);
      if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
      return focusLensAnswer(srv.lens, path, params, (sentence) => srv.faults.push(sentence));
    }
    if (isReach(path, params)) {
      srv.reaches.push({ path, params });
      srv.order.push(`${path}?${new URLSearchParams(params)}`);
      if (srv.reachHeld) await new Promise((go) => { srv.reachWaiting.push({ path, params, go }); });
      const fail = srv.errors.get(`${reachIdOf(path) || params.node}/reach/${params.dir}`);
      if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
      return reachAnswer(srv.ladders, path, params, (sentence) => srv.faults.push(sentence));
    }
    srv.order.push(params ? `${path}?${new URLSearchParams(params)}` : path);
    srv.asked.push(params ? { path, params } : { path });
    const wrong = requestFaults(path, params);
    if (wrong.length) {
      srv.faults.push(...wrong);
      throw apiError('INVALID_INPUT', wrong[0], 400);
    }
    if (srv.held) await new Promise((go) => { srv.waiting.push({ path, params, go }); });
    const route = routeOf(path);
    const id = idOf(path);
    const fail = srv.errors.get(route === 'group' ? `${id}/group` : id);
    if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
    const entry = srv.nodes.get(id);
    if (!entry) {
      const { status, body } = errorSample('a Node the model does not have');
      throw apiError(body.error.code, body.error.message, status);
    }
    let answer;
    if (route === 'node') answer = structuredClone(entry.answer);
    else {
      const rows = entry.pages[`${params.side}/${params.group}`] || [];
      const offset = params.offset === undefined ? 0 : params.offset;
      const limit = params.limit === undefined ? CONTRACT.values.page : params.limit;
      const kind = CODE.includes(params.group) ? 'files' : 'nodes';
      answer = { result: { id, side: params.side, group: params.group, kind, total: rows.length, offset, limit, cut: structuredClone(srv.pageCut),
        [kind === 'files' ? 'files' : 'rows']: structuredClone(rows.slice(offset, offset + limit)) },
      gui: { ...structuredClone(NODE_PAGE.gui), snapshotHash: entry.answer.gui.snapshotHash } }; // a page is of the model its Node's answer is of
    }
    srv.faults.push(...answerFaults(route, answer, { path, params }));
    return strict(route, answer, (sentence) => srv.faults.push(sentence));
  };
  return srv;
}

// The browser's address and history: entries of {hash, state}; a state is copied as the browser copies it.
export function fakeNav(hash = '') {
  const nav = { entries: [{ hash, state: null }], at: 0 };
  nav.read = () => nav.entries[nav.at].hash;
  nav.state = () => nav.entries[nav.at].state;
  nav.push = (to, state) => {
    nav.entries.splice(nav.at + 1);
    nav.entries.push({ hash: to, state: structuredClone(state) });
    nav.at += 1;
  };
  nav.replace = (to, state) => { nav.entries[nav.at] = { hash: to, state: structuredClone(state) }; };
  nav.go = (by) => { nav.at = Math.max(0, Math.min(nav.entries.length - 1, nav.at + by)); };
  nav.hashes = () => nav.entries.map((entry) => entry.hash);
  return nav;
}

export const partsOf = (hash) => hash.replace(/^#/, '').split('/').slice(1);
export const RECENT = Array.from({ length: 10 }, (_, at) => ({ id: at ? `n_recent_${at}` : 'n_api_order', key: at ? `REC-${pad(at)}` : 'API-001', title: `Recent ${at}`, layer: 'L4' }));

// The screen on the stand-in DOM, with the page's parts as recorders. `open(hash)` is what the page does
// with an address (typed, or after Back and Forward): the screen is told the parts after #focus.
export function mount(t, { hash = '', nodes, recent = RECENT, bar = false } = {}) {
  const dom = installDom();
  t.after(dom.remove);
  const root = dom.el('div');
  const barBox = bar ? dom.el('div') : null;
  dom.document.body.append(...[barBox, root].filter(Boolean));
  const srv = server(nodes);
  const nav = fakeNav(hash);
  const calls = { targets: [], details: [], search: 0, review: [], reviewNames: [], failures: [], open: true, recent, lists: [], snapshots: [], lenses: [], toasts: [] };
  // The page's one rule for the lens a Node opens with (wiring.mjs), and a record of each time it is asked.
  const lens = (asked) => {
    calls.lenses.push(asked);
    return defaultLens(asked);
  };
  const screen = new FocusScreen(root, { bar: barBox, request: srv.request, nav, isOpen: () => calls.open, layerNames: () => ({ L1: 'Business', L4: 'API' }),
    recent: () => calls.recent, onTarget: (id, detail) => { calls.targets.push(id); if (detail) calls.details.push([id, detail]); }, openSearch: () => { calls.search += 1; },
    openReview: (address, names) => { calls.review.push(address); calls.reviewNames.push(names); }, onFailure: (error) => calls.failures.push(error.code), defaultLens: lens,
    openList: (query) => calls.lists.push(query), onSnapshot: (hash) => calls.snapshots.push(hash), toast: (words, tone) => calls.toasts.push([tone, words]) });
  const page = { dom, root, bar: barBox || root, srv, nav, calls, screen };
  page.open = async (to) => {
    if (to !== undefined && to !== nav.read()) nav.push(to, null);
    screen.openRoute(partsOf(nav.read()));
    await settled();
  };
  page.back = async (by = -1) => { // the browser's Back or Forward: the entry changes, then the page reads the address
    nav.go(by);
    screen.openRoute(partsOf(nav.read()));
    await settled();
  };
  page.all = (selector) => [...root.querySelectorAll(selector)];
  page.group = (side, key) => page.all('.fx-group').find((el) => el.dataset.side === side && el.dataset.key === key);
  page.act = (act, within = root) => [...within.querySelectorAll(`[data-act=${act}]`)];
  // A press: the keyboard is on the control, its listeners run, and what they started goes as far as it
  // can (an answer the server holds back is not waited for).
  page.press = async (el) => {
    assert.ok(el, 'the control to press is on the screen');
    el.focus();
    el.click().catch((error) => srv.faults.push(`a listener threw: ${error && error.stack ? error.stack : error}`));
    await settled();
  };
  // The path as it reads: `Start UX-011 ←depends_on API-001`.
  page.path = () => [...page.bar.querySelectorAll('.fx-crumbs li')].map((li) => [li.querySelector('.fx-via'),
    li.querySelector('.fx-step') || li.querySelector('.fx-fold') || li.querySelector('.fx-home') || li.querySelector('span')].filter(Boolean).map((el) => el.textContent).join(' ')).join(' ');
  page.title = () => root.querySelector('[data-act=title]');
  page.live = () => root.querySelector('.fx-live').textContent;
  page.done = () => assert.deepEqual(srv.faults, [], 'every request and every answer is one the contract allows, and the page read no field it does not have');
  return page;
}

// A key of the keyboard as the screen's listener gets it.
export function key(fields) {
  const event = { key: 'ArrowLeft', altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, repeat: false, target: null, defaultPrevented: false,
    preventDefault() { event.defaultPrevented = true; }, ...fields };
  return event;
}
