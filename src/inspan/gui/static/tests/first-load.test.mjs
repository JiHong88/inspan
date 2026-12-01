// What the page asks of the server when it starts, and when the one read of the whole model is made.
// No tab reads every Node of the model, ever. /api/bulk (the ledger's map: the largest answer the page
// knows) is read by the Overview alone, when that tab is opened and after its own answer.
// app.mjs starts the page when it is imported and cannot run here: its screens are run on the stand-in
// pages, and what it asks itself is read from its source.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';

import { bulkLoader, dropBulk, loadBulk } from '../bulk.mjs';
import { OverviewScreen } from '../overview.mjs';
import { installDom, installFetch, settled } from './fake-dom.mjs';
import { S } from '../i18n.mjs';
import { WHOLE } from './focus-standin.mjs';
import { mount } from './home-standin.mjs';

const folder = new URL('../', import.meta.url);
const modules = readdirSync(folder).filter((name) => name.endsWith('.mjs') && !name.startsWith('strings.'));
const source = (name) => readFileSync(new URL(name, folder), 'utf8');
const code = (name) => source(name).split('\n').map((line) => line.replace(/(^|\s)\/\/.*$/, '')).join('\n'); // without its comments
const WHOLE_MODEL = /\/api\/bulk\b/;

test('the Connections tab as the first screen asks for what it shows and for nothing of the whole model', async (t) => {
  // Without an address: the numbers of Home, and no Node.
  const start = mount(t);
  await start.open();
  assert.deepEqual([start.srv.asked.map((request) => request.path), start.p1.paths()], [['/api/home'], []]);
  start.done();
  // The address of a Node: that Node (the page knows its ID and nothing else of it), and not Home.
  const id = WHOLE.result.target.id;
  const node = mount(t, { hash: `#focus/node/${id}` });
  await node.open();
  assert.deepEqual([node.srv.asked, node.p1.asked.map((request) => request.path)], [[], [`/api/focus/node/${id}`]]);
  node.done();
  // The address of a list: its first page.
  const list = mount(t, { hash: '#find/nodes?row=L6' });
  await list.open();
  assert.deepEqual([list.srv.asked.map((request) => request.path), list.p1.paths()], [['/api/find'], []]);
  assert.equal(list.srv.finds()[0].limit <= 50, true, 'a page of the list, never all of it');
  list.done();
  // The stand-in servers refuse a path the contract does not name, so none of the three asked for another.
  for (const page of [start, node, list]) {
    for (const request of [...page.srv.asked, ...page.p1.asked]) assert.doesNotMatch(request.path, WHOLE_MODEL);
  }
});

test('every address of the first tab asks for what it shows, and none asks for the whole model: not the old addresses of the map, not a file', async (t) => {
  const id = WHOLE.result.target.id;
  const FILE = 'a_cart_api'; // a file of the contract's samples (lens-contract.json): bound to Nodes of two layers
  const LOOSE = 'a_notes'; // and one bound to no Node
  const LONG = `a_${'0'.repeat(79)}`; // longer than the server's ID pattern: never asked for
  // [address, where the page lands, the paths the Focus routes are asked]. The four old addresses:
  // #flow/<Node ID>, #flow/<file ID>, #flow and #explore/<id>, each where it belongs.
  const cases = [
    ['#flow', '#focus', []],
    ['#flow/', '#focus', []],
    ['#explore', '#focus', []],
    [`#flow/${id}`, `#focus/node/${id}`, [`/api/focus/node/${id}`]],
    [`#explore/${id}`, `#focus/node/${id}`, [`/api/focus/node/${id}`]],
    [`#flow/${FILE}`, `#focus/file/${FILE}`, [`/api/focus/file/${FILE}`]],
    [`#explore/${FILE}`, `#focus/file/${FILE}`, [`/api/focus/file/${FILE}`]],
    [`#flow/${LOOSE}`, `#focus/file/${LOOSE}`, [`/api/focus/file/${LOOSE}`]],
    ['#flow/a_nothing_here', '#focus/file/a_nothing_here', ['/api/focus/file/a_nothing_here']],
    ['#flow/a_x', '#focus/file/a_x', ['/api/focus/file/a_x']],
    [`#flow/${LONG}`, `#focus/file/${LONG}`, []],
    ['#flow/n_nobody_here', '#focus/node/n_nobody_here', ['/api/focus/node/n_nobody_here']],
    ['#flow/not%20an%20id!', '#focus/node/not%20an%20id!', []],
    [`#focus/file/${FILE}`, `#focus/file/${FILE}`, [`/api/focus/file/${FILE}`]],
    ['#focus', '#focus', []],
    [`#focus/node/${id}`, `#focus/node/${id}`, [`/api/focus/node/${id}`]],
    ['#find/nodes?row=L6', '#find/nodes?row=L6', []],
  ];
  for (const [hash, lands, asked] of cases) {
    const page = mount(t, { hash });
    await page.open();
    await settled();
    assert.equal(page.nav.read(), lands, `${hash} lands on ${lands}`);
    assert.equal(page.nav.entries.length, 1, `${hash}: the address is replaced in its entry, never added`);
    assert.deepEqual(page.p1.paths(), asked, `${hash}: the Focus routes`);
    for (const path of [...page.srv.asked.map((request) => request.path), ...page.p1.paths()]) {
      assert.doesNotMatch(path, WHOLE_MODEL, `${hash} asks nothing of the whole model`);
      assert.match(path, /^\/api\/(home|find|focus\/(node|file)\/[^/]+)$/, `${hash}: ${path} is a route of the first tab`);
    }
    assert.deepEqual(page.calls.failures, [], hash);
    page.done();
  }
  // What each file address shows: the file's screen, or that the model has no such file.
  for (const [hash, heading] of [[`#flow/${FILE}`, 'src/api/cart.ts'], [`#flow/${LOOSE}`, 'src/api/notes.ts'], ['#flow/a_nothing_here', S.focus.file.unknown],
    ['#flow/a_x', S.focus.file.unknown], [`#flow/${LONG}`, S.focus.unshowable]]) {
    const page = mount(t, { hash });
    await page.open();
    assert.equal(page.focusRoot.querySelector('[data-act=title]').textContent, heading, hash);
    page.done();
  }
});

test('no module of the page reads the whole Node set; the page itself asks for the project\'s facts alone', () => {
  const app = code('app.mjs');
  assert.deepEqual([...app.matchAll(/\bapi\('([^']+)'/g)].map((found) => found[1]), ['/api/project'], 'app.mjs makes one request of its own');
  const start = app.slice(app.indexOf('async function start()'));
  assert.doesNotMatch(start, /loadBulk|dropBulk|\/api\//, 'and its start names no route');
  // A path is put together only from a literal that names its route: no module builds /api/<something> from a variable.
  for (const name of modules) {
    assert.doesNotMatch(code(name), /['"`]\/api\/['"`]\s*\+|`\/api\/\$\{/, `${name} builds no route from a variable`);
  }
  // The routes the page names at all: none of them is the whole model but the one loader of /api/bulk.
  const routes = [...new Set(modules.flatMap((name) => [...code(name).matchAll(/['"`]\/api\/([a-z]+)/g)].map((found) => found[1])))].sort();
  assert.deepEqual(routes, ['broken', 'bulk', 'deferred', 'export', 'exports', 'find', 'focus', 'history', 'home', 'nodes', 'open', 'overview', 'pending', 'project', 'quality', 'review', 'search', 'status', 'steps', 'structure', 'views']);
  const naming = (route) => modules.filter((name) => code(name).includes(`'${route}'`));
  assert.deepEqual(naming('/api/bulk'), ['bulk.mjs']);
  assert.deepEqual(modules.filter((name) => /\/api\/(artifacts|focus\/file)/.test(code(name))), ['focus.mjs'], 'a file is read in one place: its screen (file Focus)');
  assert.equal(modules.filter((name) => /FlowScreen|from '\.\/flow\.mjs'/.test(code(name))).length, 0, 'no module makes or imports the map');
  // The loader of /api/bulk is used by the Overview to read, and by the page only to drop what is kept.
  const users = modules.filter((name) => name !== 'bulk.mjs' && /from '\.\/bulk\.mjs'/.test(code(name)));
  assert.deepEqual(users, ['app.mjs', 'overview.mjs']);
  assert.match(source('app.mjs'), /^import \{ dropBulk \} from '\.\/bulk\.mjs';$/m);
  assert.match(source('overview.mjs'), /^import \{ loadBulk \} from '\.\/bulk\.mjs';$/m);
});

test('the Overview asks for /api/bulk when it is opened, and only once its own answer is here', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  let answerOverview;
  const net = installFetch((url) => (url.startsWith('/api/overview')
    ? new Promise((resolve) => { answerOverview = resolve; })
    : { result: null, gui: { snapshotHash: 'h1' } }));
  t.after(() => { net.remove(); bulkLoader.invalidate(); });
  bulkLoader.invalidate();
  const drawn = [];
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { root: dom.el('div'), harness: null, retryTimer: null, loading: null, hash: null, draw(bulk) { drawn.push(bulk); } });
  assert.deepEqual(net.asked, [], 'a screen that is not shown asks for nothing');
  const shown = screen.show();
  await settled();
  assert.deepEqual(net.asked, ['/api/overview'], 'the tab is opened: its own answer first, and /api/bulk not beside it');
  answerOverview({ result: { snapshotHash: 'h1' }, gui: { snapshotHash: 'h1' } });
  await shown;
  assert.deepEqual(net.asked, ['/api/overview', '/api/bulk', '/api/find?kind=changes&limit=10', '/api/pending'],
    'the recent changes and the pending requests once the grid is drawn');
  assert.deepEqual(drawn, [{ result: null, gui: { snapshotHash: 'h1' } }], 'and the grid is drawn with both');
  assert.equal(screen.hash, 'h1');
});

test('"model changed" drops the kept /api/bulk answer without a request; the next reader asks again', async (t) => {
  let n = 0;
  const net = installFetch(() => { n += 1; return { result: { ledgerRevision: n }, gui: { snapshotHash: 'h1' } }; });
  t.after(() => { net.remove(); bulkLoader.invalidate(); });
  bulkLoader.invalidate();
  assert.equal((await loadBulk({ snapshot: 'h1' })).result.ledgerRevision, 1);
  assert.equal((await loadBulk({ snapshot: 'h1' })).result.ledgerRevision, 1, 'kept for its snapshot');
  dropBulk();
  assert.deepEqual(net.asked, ['/api/bulk'], 'dropping asks for nothing');
  assert.equal((await loadBulk({ snapshot: 'h1' })).result.ledgerRevision, 2);
  assert.deepEqual(net.asked, ['/api/bulk', '/api/bulk']);
});

test('an address that changes while the page starts is read once the screens exist: the page listens for it only then (browser-truth-4)', () => {
  const app = code('app.mjs');
  const start = app.slice(app.indexOf('async function start()'));
  const listens = ['popstate', 'hashchange'].map((type) => start.indexOf(`window.addEventListener('${type}', readAddress)`));
  assert.ok(listens.every((at) => at > 0), 'it listens for both');
  for (const made of ['await loadProject()', 'focus = new FocusScreen(', 'find = new FindScreen(', 'home = new HomeScreen(']) {
    assert.ok(start.indexOf(made) > 0 && listens.every((at) => at > start.indexOf(made)), `after ${made}`);
  }
  assert.equal(app.split("addEventListener('hashchange'").length, 2, 'and nowhere else');
});
