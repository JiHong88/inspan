import assert from 'node:assert/strict';
import test from 'node:test';

import { existsSync, readFileSync, readdirSync } from 'node:fs';

import { harnessStages } from '../harness.mjs';
import { TABS } from '../wiring.mjs';
import { installDom } from './fake-dom.mjs';

test('harness stages read the overview, history, status and bulk figures', () => {
  const overview = {
    project: { approvalMode: 'strict' }, counts: { nodes: 8, edges: 13 }, validation: { status: 'passed' },
    implementation: { artifacts: { files: 0, units: 0 }, drift: { status: 'clean' },
      coverage: { withImplements: 0, implementationNodes: 5, specsWithPassingRun: 0, specNodes: 2 } },
  };
  const history = { total: 3, items: [
    { approval: { status: 'approved' }, executionStatus: 'committed' },
    { approval: { status: 'not_required' }, executionStatus: 'committed' },
    { approval: { status: 'rejected' }, executionStatus: 'failed' },
  ] };
  const stages = harnessStages({ overview, status: { pending: ['t1'] }, history, bulk: { result: { progress: { reflected: 4, total: 9 } } } });
  const by = Object.fromEntries(stages.map((s) => [s.id, s]));
  assert.deepEqual(stages.map((s) => s.id), ['input', 'proposal', 'approval', 'apply', 'model', 'code', 'verify']);
  assert.deepEqual([by.input.value, by.input.of], [4, 9]);
  assert.equal(by.proposal.value, 3);
  assert.deepEqual([by.approval.value, by.approval.rejected, by.approval.mode], [1, 1, 'strict']);
  assert.deepEqual([by.apply.value, by.apply.pending, by.apply.tone], [2, 1, 'err']);
  assert.equal(by.model.tone, '');
  assert.equal(by.code.tone, 'idle', 'no registered files');
  assert.equal(by.verify.tone, 'idle');
  const bare = harnessStages({ overview, status: null, history: null, bulk: null });
  assert.equal(bare[0].value, null);
  assert.equal(bare[1].value, null);
  assert.equal(bare[3].tone, '');
});

test('the first screen neither waits for /api/bulk nor asks for it', () => {
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const start = app.slice(app.indexOf('async function start()'));
  assert.ok(start.indexOf('readHash();') > 0, 'the first screen asks for its own data');
  assert.doesNotMatch(app, /loadBulk|\bapi\('\/api\/bulk/, 'and the page asks for no /api/bulk (first-load.test.mjs)');
});

test('the first tab holds the Connections screen and the details, and nothing of the map that it once was', async () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const nav = [...html.matchAll(/id="nav-([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(nav, ['focus', 'overview', 'structure', 'steps', 'docs', 'review'], 'Connections first; the Review tab comes after the five that only read');
  for (const id of ['view-focus', 'model-count', 'focus-bar', 'focus-screen', 'find-screen', 'detail', 'split-right', 'ov-harness', 'ov-open-flow']) {
    assert.match(html, new RegExp(`id="${id}"`), id);
  }
  // The map's own elements: its centre, its bar, the way back from it, its Edge filter and the place in the flow.
  for (const id of ['flow-map', 'flow-bar', 'map-back', 'f-edge', 'flow-place']) assert.doesNotMatch(html, new RegExp(`id="${id}"`), `${id} went with the map`);
  assert.doesNotMatch(html, /id="(focus-bar|focus-screen)"[^>]* hidden/, 'the Connections screen is what the tab shows');
  assert.doesNotMatch(html, /explore|cytoscape|id="canvas"|id="legend"/i);
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  assert.match(app, /const FLOW_PANELS = \{ right: \{ min: 300, max: 760, initial: 480 \} \};/, 'one side panel: the details; no list of every Node stands on the left');
  assert.match(app, /store: 'inspan:flow-panels'/, 'the width a viewer gave the details is kept under the key it always had');
  assert.doesNotMatch(app, /graph\.mjs|flow\.mjs|FlowScreen|EDGE_STATUSES|setView\('explore'\)/);
  assert.ok(!existsSync(new URL('../graph.mjs', import.meta.url)) && !existsSync(new URL('../vendor', import.meta.url)));
  const { S } = await import('../strings.en.mjs');
  assert.equal(S.views.explore, undefined);
  assert.equal(S.views.flow, undefined);
  assert.equal(S.flow, undefined, 'the map\'s words went with it');
  assert.equal(S.ov.openExplore, undefined);
  assert.equal(typeof S.harness.stage.model.what, 'string');
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  assert.match(css, /\n\.fdot \{/, 'the business steps screen still draws its dot with this rule');
  assert.doesNotMatch(css, /\.fmap\b|\.fnode|\.fedge|\.fscroll|\.fhead|#flow-|#f-edge|center-map|mapback|maplink/, 'no rule is left for an element of the map');
});

// index.html put on the stand-in DOM, element by element (tag, attributes, nesting), as a browser builds it.
function pageOf(dom) {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8').replace(/<!--[\s\S]*?-->/g, '');
  const inner = (tag) => html.slice(html.indexOf(`<${tag}>`) + tag.length + 2, html.indexOf(`</${tag}>`));
  const body = inner('head') + inner('body'); // the stand-in document has a body alone: the head's elements stand in it first
  const VOID = new Set(['meta', 'link', 'input', 'br', 'img', 'hr']);
  const open = [dom.document.body];
  for (const [, close, tag, attrs] of body.matchAll(/<(\/?)([a-z][a-z0-9-]*)([^>]*)>/gi)) {
    if (close) {
      assert.equal(open.pop().localName, tag.toLowerCase(), `index.html closes ${tag} where it was opened`);
      continue;
    }
    const el = dom.el(tag);
    for (const [, name, value] of attrs.matchAll(/([a-z][\w:-]*)(?:="([^"]*)")?/gi)) el.setAttribute(name, value === undefined ? '' : value);
    open[open.length - 1].append(el);
    if (!VOID.has(tag.toLowerCase())) open.push(el);
  }
  assert.equal(open.length, 1, 'every element of index.html is closed');
  return dom.document;
}

test('nothing in the page names an element that is gone: every id a module or the style sheet asks for stands in index.html', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const doc = pageOf(dom);
  const folder = new URL('../', import.meta.url);
  const modules = readdirSync(folder).filter((name) => name.endsWith('.mjs') && !name.startsWith('strings.'));
  const code = (name) => readFileSync(new URL(name, folder), 'utf8').split('\n').map((line) => line.replace(/(^|\s)\/\/.*$/, '')).join('\n');
  // What the modules ask of the document: $(selector), $$(selector), document.querySelector(All)(selector).
  // `#nav-${name}` and `#view-${...}` stand for every tab; an id put together of anything else is one a module makes itself.
  const asked = [];
  for (const name of modules) {
    for (const [, how, selector] of code(name).matchAll(/(\$\$?|document\.querySelector(?:All)?)\(\s*['`]([^'`]+)['`]/g)) {
      const each = /#(nav|view)-\$\{[^}]+\}/.test(selector) ? TABS.map((tab) => selector.replace(/\$\{[^}]+\}/, tab)) : [selector];
      for (const one of each) if (!one.includes('${')) asked.push({ name, how, selector: one });
    }
  }
  assert.ok(asked.length > 50, `the modules ask for ${asked.length} elements`);
  for (const { name, selector } of asked) {
    const first = selector.trim().split(/\s+|>/)[0];
    // The element the selector starts from stands in the page; a selector made only of what index.html holds finds its element.
    assert.ok(doc.querySelector(first), `${name}: ${first} (of '${selector}') is in index.html`);
    if (selector === first) assert.ok(doc.querySelector(selector), `${name}: '${selector}' finds an element`);
  }
  // The style sheet styles no id the page does not have.
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
  const styled = [...new Set([...css.matchAll(/([^{}]+)\{/g)].flatMap((found) => [...found[1].matchAll(/#([A-Za-z][\w-]*)/g)].map((m) => m[1])))].sort();
  assert.deepEqual(styled.filter((id) => !doc.querySelector(`#${id}`)), [], 'every id of app.css is an element of index.html');
  // The SVG filters the style sheet draws with (url(#…)) stand in the page too.
  const filters = [...new Set([...css.matchAll(/url\(#([\w-]+)\)/g)].map((found) => found[1]))].sort();
  assert.deepEqual(filters, ['fx-goo', 'fx-lens']);
  assert.deepEqual(filters.filter((id) => doc.querySelector(`#${id}`)?.tagName.toLowerCase() !== 'filter'), [], 'every filter of app.css is a <filter> of index.html');
  // And the other way: an id of index.html that no module asks for is one the page keeps for a reason of its own.
  const ids = [...readFileSync(new URL('../index.html', import.meta.url), 'utf8').matchAll(/\bid="([^"]+)"/g)].map((found) => found[1]);
  const named = new Set(asked.map(({ selector }) => selector.trim().split(/\s+|>/)[0].slice(1)));
  assert.deepEqual(ids.filter((id) => !named.has(id) && !styled.includes(id) && !filters.includes(id)), ['flow-center', 'model-count', 'panel-right'],
    'the centre and the details column (named by aria-controls) and the counts\' paragraph');
  // The elements of the map, by their ids and classes, are named nowhere: not in the page, not in a module, not in the style sheet.
  const gone = /\b(flow-map|flow-bar|flow-place|map-back|f-edge|fmap|fnode|fedge|fscroll|fx-maplink|mapback|center-map)\b/;
  for (const name of [...modules, 'index.html', 'app.css']) {
    const text = readFileSync(new URL(name, folder), 'utf8');
    assert.doesNotMatch(name === 'app.css' || name === 'index.html' ? text : code(name), gone, name);
  }
});
