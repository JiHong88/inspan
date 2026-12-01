// What a number of the Overview tab opens: every place that used to hand the left Node list a set of IDs
// now names a list of the Connections tab (find.mjs) and the server makes it. Each opener is pressed on
// the stand-in page of home-standin.mjs, whose server holds every request to home-contract.json: the
// request is the one the contract's table names, the list lands as the tab's centre under its address,
// and the total it shows is the number the Overview showed. The figures are the cases of the contract
// file (`items`), which the server's lists are held to as well (tests/test_gui_home.py).
import assert from 'node:assert/strict';
import test from 'node:test';

import { h } from '../dom.mjs';
import { PAGE, findAddress, findQuery } from '../find.mjs';
import { S } from '../i18n.mjs';
import { OverviewScreen } from '../overview.mjs';
import { flushFocus } from './fake-dom.mjs';
import { CONTRACT, itemCases, requestFaults } from './home-contract.mjs';
import { HOME, NAMES, mount } from './home-standin.mjs';

const { values } = CONTRACT;
const L = S.find.list;
const total = (page) => page.findRoot.querySelector('.fl-total b').textContent;
const ids = (entries) => entries.map((entry) => entry.id);

// The parts of a GET /api/overview result that the openers read, from one case of the contract file. The
// server counts every item with the function its list is made with (`items` of the answer:
// gui_find.overview_items, held to these cases by tests/test_gui_home.py): here a count is the length of
// the entries the case names for the item.
function figures(entry, { layers = [] } = {}) {
  const more = entry.figures || {};
  const nodes = more.implementation ? more.implementation.nodes : [];
  const isolated = more.relations ? more.relations.isolated : [];
  const findings = more.quality ? more.quality.findings : [];
  const unmapped = more.contentSchemas ? more.contentSchemas.nodes : [];
  const count = (pick) => nodes.filter(pick).length;
  const named = { ...entry.ids, ...(entry.findings || {}) };
  const items = Object.fromEntries(values.items.filter((item) => !(item in values.itemArguments)).map((item) => [item, (named[item] || []).length]));
  return {
    traces: { features: [], total: entry.features.length, gapped: 0 },
    implementation: { testRuns: entry.checked ? { records: 0 } : null, nodes: [], tableRows: 0, layers: ['L4', 'L6'], observations: { counts: {} }, drift: { status: 'clean' },
      units: { status: 'not_checked' }, artifacts: { files: 3, units: 0, filesWithUnits: 0 },
      coverage: { implementationNodes: count((n) => n.implementationLayer), withImplements: count((n) => n.implementationLayer && n.implements.length),
        specNodes: count((n) => n.layer === 'L6'), specsWithVerifies: count((n) => n.layer === 'L6' && n.verifies.length), specsWithPassingRun: 0 } },
    relations: { totals: { confirmed: 4, suggested: 0, rejected: 0 }, byType: {}, watchPaths: { withPaths: 0, total: 0 },
      suggestedPairs: { pairs: [], morePairs: 0, moreEdges: 0 } },
    contentSchemas: { withoutSchema: unmapped.length }, quality: { status: 'reported' },
    checks: { cycles: [], validationErrors: 0, validationWarnings: 0, isolatedNodes: isolated.length, nodesWithoutContentSchema: unmapped.length,
      qualityFindings: { warning: findings.filter((f) => f.severity === 'warning').length, info: findings.filter((f) => f.severity === 'info').length } },
    validation: { errors: [], foldedWarnings: 0 }, broken: null, impact: { items: [], more: 0 }, options: { topImpact: 5 },
    layers, layerFlows: [], items, warnings: [], warningCount: 0,
  };
}

// The stand-in page with the Overview tab beside its Connections tab: the parts of the screen are drawn
// into an element of their own, and the screen is handed the page's opener of a list as app.mjs hands it
// (openList: the Connections tab is shown with the list as its centre; the Overview is hidden with its tab).
async function overviewPage(t) {
  const page = mount(t);
  globalThis.ResizeObserver = class { observe() {} }; // a bar of the ladder watches its width; nothing is laid out here
  t.after(() => { delete globalThis.ResizeObserver; });
  await page.read();
  const root = page.dom.el('main');
  page.dom.document.body.append(root);
  page.screenOf = (d, more = {}) => {
    const screen = Object.create(OverviewScreen.prototype);
    return Object.assign(screen, { root, data: d, layerNames: NAMES, runsChecked: d.implementation.testRuns !== null, harness: null, selected: null, toast() {}, revealCard() {},
      openReview() {}, openNode: (id, tab) => page.calls.nodes.push(tab ? `${id}/${tab}` : id),
      openList: (query) => { root.hidden = true; page.calls.view = 'focus'; page.show('find'); page.find.open(query); }, ...more });
  };
  // The Overview tab is the one on screen, showing these parts.
  page.draw = (...parts) => {
    page.find.keep();
    page.calls.view = 'overview';
    root.hidden = false;
    root.replaceChildren(...parts.flat(Infinity).filter(Boolean));
  };
  // One opener pressed: the request, the address, the centre, the total of the list and the keyboard.
  page.opens = async (control, query, n, why, unit = 'nodes') => {
    const before = page.srv.finds().length;
    await page.press(control);
    assert.deepEqual(requestFaults('/api/find', { ...query, limit: PAGE }), [], `${why}: a request the contract names`);
    assert.equal(page.srv.finds().length, before + 1, `${why}: one request`);
    assert.deepEqual(page.srv.last(), { path: '/api/find', params: { ...query, limit: PAGE } }, why);
    assert.equal(page.nav.read(), findAddress(findQuery(query)), `${why}: the list has its address`);
    assert.deepEqual([page.calls.view, page.calls.center, root.hidden], ['focus', 'find', true], `${why}: the list is the centre of the Connections tab`);
    assert.equal(total(page), L.total[unit](n), `${why}: the total of the list is the number the Overview showed`);
    assert.equal(page.rows().length, Math.min(n, PAGE), why);
    flushFocus();
    assert.ok(page.dom.document.activeElement === page.title(), `${why}: the keyboard is on the heading of the list, not on a control that went with the Overview`);
  };
  return page;
}

test('every "to fix" item that counts a set of the figures opens the list of that set, and the list has as many rows as the item says', async (t) => {
  const page = await overviewPage(t);
  const pressed = new Set();
  for (const entry of itemCases()) {
    const d = figures(entry);
    const sets = d.items;
    page.srv.items = { ...sets }; // the server lists what it counted
    const screen = page.screenOf(d);
    for (const item of ['badRuns', 'noTests', 'noRun', 'runsUnchecked', 'noCode', 'isolated', 'disputed', 'quality']) {
      page.draw(screen.attention(d, null));
      const line = page.all('li', page.dom.document.body).find((li) => li.dataset.item === item);
      if (!sets[item]) {
        assert.equal(line, undefined, `${entry.name}: ${item} counts nothing and is not listed`);
        continue;
      }
      assert.equal(line.querySelector('b').textContent, String(sets[item]), `${entry.name}: ${item}`);
      assert.equal(line.querySelector('span').textContent, S.ov.att[item](sets[item]));
      await page.opens(line.querySelector('button'), { kind: 'ids', item }, sets[item], `${entry.name}: ${item}`, item === 'quality' ? 'findings' : 'nodes');
      pressed.add(item);
    }
    // An item that names no set of the figures has no list: nothing to open. Suggested Edges are no line of the
    // model checks: they are open items (the open-items card), and a card of this tab counts them by layer pair.
    page.draw(screen.attention({ ...d, checks: { ...d.checks, validationErrors: 1 }, relations: { ...d.relations, totals: { ...d.relations.totals, suggested: 2 } } }, null));
    const others = page.all('li', page.dom.document.body).filter((li) => ['errors', 'suggested'].includes(li.dataset.item));
    assert.deepEqual(others.map((li) => [li.dataset.item, li.querySelectorAll('button').length]), [['errors', 0]]);
  }
  assert.deepEqual([...pressed].sort(), ['badRuns', 'disputed', 'isolated', 'noCode', 'noRun', 'noTests', 'quality', 'runsUnchecked'], 'the cases of the contract reach every item');
  page.done();
});

test('the numbers of the checks card and of the implementation card open their lists; a number that is not the length of its set opens nothing', async (t) => {
  const page = await overviewPage(t);
  const entry = itemCases().find((found) => found.figures);
  const d = figures(entry);
  const sets = d.items;
  page.srv.items = { ...sets };
  const screen = page.screenOf(d);
  const cli = { edges: null, impact: null, validate: null, artifacts: null };
  const stat = (label) => page.all('.stat-item', page.dom.document.body).find((item) => item.querySelector('small').textContent.startsWith(label));
  const cases = [
    [S.ov.isolated, 'isolated', '2', 2, 'nodes'], [S.ov.findings, 'findings', '3', 3, 'findings'], [S.ov.withoutSchema, 'withoutSchema', '1', 1, 'nodes'],
    // "with / all": the list holds the Nodes without.
    [S.ov.withImplements, 'noCode', '2 / 4', 2, 'nodes'], [S.ov.withVerifies, 'noTests', '1 / 2', 1, 'nodes'],
  ];
  for (const [label, item, shown, n, unit] of cases) {
    page.draw(screen.detailCards(d, cli));
    const number = stat(label).querySelector('button');
    assert.ok(number, `${label} is a control`);
    assert.equal(number.textContent, shown, label);
    assert.equal(n, sets[item], `${label}: the number is the total the server counted for ${item}`);
    await page.opens(number, { kind: 'ids', item }, n, label, unit);
  }
  assert.equal(stat(S.ov.withImplements).querySelector('button') === null, false);
  // A number Core counted another way than the set promises no list: it is text.
  const off = structuredClone(d);
  Object.assign(off.checks, { isolatedNodes: 3, nodesWithoutContentSchema: 2, qualityFindings: { warning: 2, info: 2 } });
  Object.assign(off.implementation.coverage, { withImplements: 1, specsWithVerifies: 0 });
  page.draw(page.screenOf(off).detailCards(off, cli));
  for (const [label] of cases) assert.equal(stat(label).querySelector('button'), null, `${label}: no list for a number that is not its set's`);
  assert.deepEqual(cases.map(([label]) => stat(label).querySelector('.n').textContent), ['3', '4', '2', '1 / 4', '0 / 2'], 'the numbers stay on the page as Core counted them');
  // Zero opens nothing, and quality that was not computed has no number at all.
  const none = figures(itemCases()[0]);
  none.quality.status = 'not_checked';
  page.draw(page.screenOf(none).detailCards(none, cli));
  assert.deepEqual([S.ov.isolated, S.ov.findings, S.ov.withoutSchema].map((label) => [stat(label).querySelector('.n').textContent, stat(label).querySelectorAll('button').length]),
    [['0', 0], [S.ov.notChecked, 0], ['0', 0]]);
  page.done();
});

test('a layer of the ladder opens the Nodes of that layer', async (t) => {
  const page = await overviewPage(t);
  const rows = HOME.result.matrix.rows.filter((row) => row.key !== 'broken'); // the stand-in's lists of a layer have as many rows as Home says
  const d = figures(itemCases()[0], { layers: rows.map((row) => ({ layer: row.key, count: row.nodes, incoming: 0 })) });
  const screen = page.screenOf(d);
  assert.deepEqual(rows.map((row) => row.key), values.layers);
  for (const [at, row] of rows.entries()) {
    page.draw(screen.ladder(d));
    const name = page.all('button.lname', page.dom.document.body)[at];
    assert.equal(name.querySelector('small').textContent, row.key);
    assert.equal(name.title, S.ov.listLayer(row.key));
    const cells = name.parentElement.parentElement.children;
    assert.equal(cells[cells.indexOf(name.parentElement) + 1].querySelector('.n').textContent, String(row.nodes), 'the number beside the name');
    if (!row.nodes) continue;
    await page.opens(name, { kind: 'nodes', row: row.key }, row.nodes, `ladder ${row.key}`);
  }
  assert.ok(page.srv.finds().length >= 5);
  page.done();
});

test('Back from a list the Overview opened returns the keyboard to the control that opened it; the tab\'s own button leaves the keyboard alone', async (t) => {
  const page = await overviewPage(t);
  const rows = HOME.result.matrix.rows.filter((row) => row.key !== 'broken' && row.nodes);
  const d = figures(itemCases()[0], { layers: rows.map((row) => ({ layer: row.key, count: row.nodes, incoming: 0 })) });
  const screen = page.screenOf(d, { hash: 'sha256:shown' }); // the screen is drawn: showing the tab again keeps it
  const root = page.all('main', page.dom.document.body)[0];
  // the tab is shown again as the page shows it (setView): the Connections tab is hidden, the Overview is not
  const again = async () => {
    page.find.keep();
    page.calls.view = 'overview';
    page.findRoot.hidden = true;
    root.hidden = false;
    await screen.show();
    flushFocus();
  };
  page.draw(screen.ladder(d));
  const [first, second] = page.all('button.lname', root);
  await page.opens(first, { kind: 'nodes', row: rows[0].key }, rows[0].nodes, 'the ladder');
  await again(); // Back: the keyboard stood on the heading of the list, which went with its tab
  assert.ok(page.dom.document.activeElement === first, 'Back puts the keyboard on the layer name that opened the list');
  assert.equal(page.srv.finds().length, 1, 'showing the tab again asks for nothing');

  // the list opened again, and the person comes back by the tab's button: the keyboard stays on that button
  await page.opens(second, { kind: 'nodes', row: rows[1].key }, rows[1].nodes, 'the ladder, again');
  const tab = h('button', { type: 'button' }, 'Overview');
  page.dom.document.body.append(tab);
  tab.focus();
  await again();
  assert.ok(page.dom.document.activeElement === tab, 'a person who pressed the tab keeps the keyboard there');
  // and the control is not kept for a later return: Back from somewhere else moves nothing
  page.dom.document.activeElement = page.dom.document.body; // the keyboard on nothing
  await again();
  assert.ok(page.dom.document.activeElement !== second && page.dom.document.activeElement !== first, 'the kept control is used once');

  // a control that left the screen (the screen was drawn anew) is not given the keyboard
  await page.opens(first, { kind: 'nodes', row: rows[0].key }, rows[0].nodes, 'the ladder, a third time');
  first.isConnected = false;
  await again();
  assert.ok(page.dom.document.activeElement !== first);

  // the row of broken records keeps its control as well
  d.broken = { count: 2, byKind: { node: 1, edge: 1 }, detached: [], items: [] };
  const other = page.screenOf(d, { hash: 'sha256:shown', openBroken: () => { root.hidden = true; page.calls.view = 'focus'; page.show('find'); page.find.open({ kind: 'broken' }); } });
  page.draw(other.attention(d, null));
  const show = page.all('li', root).find((li) => li.dataset.item === 'broken').querySelector('button');
  await page.press(show);
  flushFocus();
  assert.ok(page.dom.document.activeElement !== show);
  page.find.keep(); page.calls.view = 'overview'; page.findRoot.hidden = true; root.hidden = false;
  await other.show();
  flushFocus();
  assert.ok(page.dom.document.activeElement === show, 'Back from the list of broken records puts the keyboard on the row\'s button');
  page.done();
});

test('the broken records open as the list of broken records: the "to fix" row, and a record that is no Node with its file in the details', async (t) => {
  const page = await overviewPage(t);
  const d = figures(itemCases()[0]);
  d.broken = { count: 2, byKind: { node: 1, edge: 1 }, detached: [],
    items: [{ entity: 'node', id: 'n_bad', path: 'model/nodes/n_bad.json', cause: 'schema', errors: ['x'] }, { entity: 'edge', id: 'e_bad', path: 'model/edges/e_bad.json', cause: 'invalid_json', errors: [] }] };
  const calls = { broken: 0, paths: [], drawer: [] };
  const screen = page.screenOf(d, { openBroken: () => { calls.broken += 1; }, openBrokenPath: (path) => calls.paths.push(path), select: (id) => calls.drawer.push(id) });
  page.draw(screen.attention(d, null));
  const line = page.all('li', page.dom.document.body).find((li) => li.dataset.item === 'broken');
  assert.equal(line.querySelector('b').textContent, '2');
  await page.press(line.querySelector('button'));
  assert.equal(calls.broken, 1, 'the row of broken records asks the page for their list');
  page.draw(screen.brokenCard(d, { validate: 'inspan validate' }, null));
  const [node, edge] = page.all('.brokencard button.link', page.dom.document.body);
  await page.press(node);
  await page.press(edge);
  assert.deepEqual(calls, { broken: 1, paths: ['model/edges/e_bad.json'], drawer: ['n_bad'] }, 'a broken Node opens in the drawer; any other record by its file');
  assert.equal(page.srv.finds().length, 0);
  page.done();
});
