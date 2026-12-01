import assert from 'node:assert/strict';
import test from 'node:test';

import { FLOWBOX, NODEBOX, PAGE, STATION, STEP_FOLD, StructureScreen, foldGroups, above, badPart, dropped, flowLayout, flowLines, isStructureAddress, levelOf,
  mapArrows, parseStructureRoute, stepArrows, stepLayout, structureAddress, structureRoute } from '../structure.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';
import { installDom, settled } from './fake-dom.mjs';

const S = en.S.structure;

test('an address names the flows, one flow, the Nodes on no flow or the layer view, each with a Node; an old layer address becomes the layer view', () => {
  assert.deepEqual(parseStructureRoute([]), { view: 'map', node: null });
  assert.deepEqual(parseStructureRoute(['flow', 'n_wf_001', 'n_us_010']), { view: 'flow', flow: 'n_wf_001', node: 'n_us_010' });
  assert.deepEqual(parseStructureRoute(['flow']), { view: 'map', node: null }, 'a flow needs its ID');
  assert.deepEqual(parseStructureRoute(['unassigned', 'n_x_001']), { view: 'unassigned', node: 'n_x_001' });
  assert.deepEqual(parseStructureRoute(['layers', 'L2', 'user_story', 'n_us_010']), { view: 'layers', layer: 'L2', area: 'user_story', node: 'n_us_010' });
  assert.deepEqual(parseStructureRoute(['L2', 'user_story']), { view: 'layers', layer: 'L2', area: 'user_story', node: null, legacy: true });
  assert.equal(parseStructureRoute(['nowhere']).unknown, true);
  assert.equal(structureRoute({ view: 'flow', flow: 'n_wf_001', node: 'n_us_010' }), 'flow/n_wf_001/n_us_010');
  assert.equal(structureRoute({ view: 'layers', layer: 'L2', node: 'n_us_010' }), 'layers/L2', 'a Node needs its type');
  assert.equal(structureRoute({ view: 'map' }), '');
  assert.equal(levelOf({ view: 'unassigned', node: 'n_x_001' }), 'unassigned');
  assert.deepEqual([structureAddress(''), structureAddress('layers')], ['#structure', '#structure/layers']);
  assert.deepEqual(['#structure', '#structure/flow/x', '#structures', '#focus', null].map(isStructureAddress), [true, true, false, false, false]);
  assert.equal(badPart({ view: 'layers', layer: 'L9' }), 'layer');
  assert.equal(badPart({ view: 'layers', layer: 'L2', area: 'a/b' }), 'area');
  assert.equal(badPart({ view: 'flow', flow: 'x' }), 'flow');
  assert.equal(badPart({ view: 'flow', flow: 'n_wf_001', node: 'x' }), 'node');
  assert.equal(badPart({ view: 'map', unknown: true }), 'view');
  assert.equal(badPart({ view: 'layers', layer: 'L2', area: 'user_story', node: 'n_us_010' }), null);
  assert.deepEqual(above({ view: 'layers', layer: 'L2', area: 'x' }, 'area'), { view: 'layers', layer: 'L2', node: null });
  assert.deepEqual(above({ view: 'flow', flow: 'n_wf_001' }, 'flow'), { view: 'map', node: null });
});

test('a rests address names a flow, or one box of it with its group, and a Node; the box part is never taken for the Node', () => {
  assert.deepEqual(parseStructureRoute(['rests', 'n_wf_001']), { view: 'rests', flow: 'n_wf_001', box: null, at: null, node: null });
  assert.deepEqual(parseStructureRoute(['rests', 'n_wf_001', 'n_us_011']), { view: 'rests', flow: 'n_wf_001', box: null, at: null, node: 'n_us_011' });
  assert.deepEqual(parseStructureRoute(['rests', 'n_wf_001', 'n_us_010@1', 'n_us_011']), { view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: '1', node: 'n_us_011' });
  assert.deepEqual(parseStructureRoute(['rests']), { view: 'map', node: null });
  for (const r of [{ view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: '1', node: 'n_us_011' }, { view: 'rests', flow: 'n_wf_001', box: 'n_br_001', at: 'flow', node: null },
    { view: 'rests', flow: 'n_wf_001', box: null, at: null, node: 'n_us_011' }]) {
    assert.deepEqual(parseStructureRoute(structureRoute(r).split('/')), r, 'an address reads back as what it was made of');
  }
  assert.equal(levelOf({ view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: '1', node: 'n_us_011' }), 'rests/n_wf_001/n_us_010@1');
  assert.equal(badPart({ view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: 'x' }), 'box');
  assert.equal(badPart({ view: 'rests', flow: 'n_wf_001', box: 'a', at: '1' }), 'box');
  assert.equal(badPart({ view: 'rests', flow: 'x', box: null }), 'flow');
  assert.equal(badPart({ view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: 'flow' }), null);
  assert.deepEqual(above({ view: 'rests', flow: 'n_wf_001', box: 'n_us_010', at: '1' }, 'box'), { view: 'flow', flow: 'n_wf_001', node: null });
});

test('a step chart runs top down; a way back arcs left, a jump or a stay arcs right, and an unknown state is counted', () => {
  const steps = { source: 'steps', steps: [{ label: 'a' }, { label: 'b' }, { label: 'c' }] };
  assert.deepEqual(stepArrows(steps).map((a) => [a.from, a.to]), [[0, 1], [1, 2]]);
  assert.equal(dropped(steps), 0);
  const machine = { source: 'transitions', steps: ['todo', 'doing', 'done'].map((label) => ({ label })),
    transitions: [{ from: 0, to: 1, condition: 'start' }, { from: 1, to: 2 }, { from: 2, to: 0 }, { from: 0, to: 2 }, { from: 1, to: 1 }, { from: 2, to: null }] };
  assert.deepEqual(stepArrows(machine).map((a) => [a.from, a.to]), [[0, 1], [1, 2], [2, 0], [0, 2], [1, 1]]);
  assert.equal(dropped(machine), 1);
  const laid = stepLayout(machine, 600);
  assert.deepEqual(laid.paths.map((p) => [p.id, p.side]), [['t0', 'down'], ['t1', 'down'], ['t2', 'left'], ['t3', 'right'], ['t4', 'right']]);
  assert.ok(laid.paths[0].label && laid.paths[1].label === null, 'only an arrow with a condition has a label place');
  assert.deepEqual(laid.stations.map((s) => s.y), [0, 88, 176]);
  assert.equal(laid.reach, laid.stations[0].x + laid.stations[0].w + 2 * STATION.lane, 'two lanes of arcs on the right');
  assert.equal(stepLayout({ source: 'steps', steps: [{ label: 'a' }, { label: 'b' }] }, 600, (i) => (i === 0 ? 2 : 0)).stations[1].y, 44 + 32 + 44);
});

const flowItem = (id, key, following = [], more = {}) => ({ id, key, title: `${key} title`, type: 'workflow', summary: `${key} does it.`, steps: 3,
  source: 'steps', broken: null, dropped: 0, nodes: 2, kinds: [{ type: 'user_story', n: 2 }], kindsMore: 0, subflows: 0, following, ...more });

test('the flow map is a step chart of the flows: an arrow to each following flow on the page, dashed when suggested', () => {
  const flows = [flowItem('n_a_001', 'A-001', [{ id: 'n_b_001', key: 'B-001', status: 'confirmed' }]),
    flowItem('n_b_001', 'B-001', [{ id: 'n_c_001', key: 'C-001', status: 'suggested' }, { id: 'n_far_001', key: 'FAR-001', status: 'confirmed' }]),
    flowItem('n_c_001', 'C-001', [{ id: 'n_a_001', key: 'A-001', status: 'confirmed' }], { summary: null, kinds: [] })];
  const chart = mapArrows(flows);
  assert.deepEqual(chart.transitions, [{ from: 0, to: 1, status: 'confirmed' }, { from: 1, to: 2, status: 'suggested' }, { from: 2, to: 0, status: 'confirmed' }],
    'a flow on another page gets no arrow');
  const laid = stepLayout(chart, 600, (i) => flowLines(flows[i], new Set(flows.map((f) => f.id))), FLOWBOX);
  assert.deepEqual(laid.paths.map((p) => [p.side, p.status]), [['down', 'confirmed'], ['down', 'suggested'], ['left', 'confirmed']]);
  assert.deepEqual(laid.stations.map((s) => s.h), [FLOWBOX.h + 4 * FLOWBOX.line, FLOWBOX.h + 5 * FLOWBOX.line, FLOWBOX.h + 2 * FLOWBOX.line],
    'title and counts, a summary, the types, a flow on another page');
});

test('a flow chart puts the Nodes of a step right of the outermost arc, the station as tall as they are, each tied level to it', () => {
  const answer = { source: 'transitions', steps: [{ label: 'a', actor: 'clerk' }, { label: 'b' }, { label: 'c' }],
    transitions: [{ from: 0, to: 1 }, { from: 1, to: 2 }, { from: 0, to: 2 }],
    groups: [{ at: 1, count: 5, deeper: 0, boxes: [1, 2, 3, 4, 5].map((n) => ({ id: `n_x_00${n}` })) }, { at: null, count: 1, deeper: 0, boxes: [{ id: 'n_w_001' }] }] };
  const meta = (i) => (i === 0 ? 1 : 0);
  const laid = flowLayout(answer, 900, meta);
  const cols = Math.floor((900 - (laid.reach + NODEBOX.indent) + NODEBOX.gap) / (NODEBOX.w + NODEBOX.gap));
  assert.equal(laid.boxes.length, 5, 'the whole-flow group is not in the chart');
  assert.ok(laid.boxes.every((b) => b.x >= laid.reach + NODEBOX.indent), 'right of the arc that jumps from a to c');
  const rows = Math.ceil(5 / cols);
  assert.ok(laid.stations[1].h >= rows * NODEBOX.h + (rows - 1) * NODEBOX.gap, 'the station is as tall as its boxes');
  assert.ok(laid.boxes.every((b) => b.y >= laid.stations[1].y && b.y + b.h <= laid.stations[1].y + laid.stations[1].h));
  assert.match(laid.links[0].d, new RegExp(`^M${laid.stations[1].x + laid.stations[1].w} ${laid.boxes[0].y + NODEBOX.h / 2} H${laid.boxes[0].x}$`));
  assert.equal(laid.stations[0].h, STATION.h + STATION.line, 'a station without Nodes is as tall as its lines');
});

test('the structure strings are in both languages with the same keys', () => {
  assert.deepEqual(Object.keys(ko.S.structure).sort(), Object.keys(S).sort());
  assert.deepEqual(Object.keys(ko.S.structure.routeMiss).sort(), Object.keys(S.routeMiss).sort());
});

// --- the screen ----------------------------------------------------------------------

const GUI = { snapshotHash: 'h1', generation: 1, cached: false, elapsedMs: 1,
  cli: { types: 'inspan types', list: 'inspan list', change: 'inspan change steps.proposal.json --project /p', get: 'inspan get n_wf_001' } };
const MAP = { flows: [flowItem('n_wf_001', 'WF-001', [{ id: 'n_wf_002', key: 'WF-002', status: 'confirmed' }]),
  flowItem('n_wf_002', 'WF-002', [{ id: 'n_wf_003', key: 'WF-003', status: 'suggested' }], { broken: 'STEPS_SHAPE', steps: 0 }),
  flowItem('n_wf_003', 'WF-003', [], { dropped: 2 })], total: 3, offset: 0, next: null, nodes: 20, unassigned: 4, cut: null };
const box = (id, key, more = {}) => ({ id, key, title: `${key} title`, layer: 'L2', type: 'user_story', lifecycle: 'draft', steps: false,
  status: 'confirmed', edgeType: 'depends_on', below: 0, sub: false, ...more });
const FLOW = { flow: { id: 'n_wf_001', key: 'WF-001', title: 'Intake', layer: 'L1', type: 'workflow', lifecycle: 'draft', summary: 'Intake.', kind: 'lane' },
  parents: [], previous: [{ id: 'n_wf_000', key: 'WF-000', title: 'Before', status: 'confirmed' }], previousMore: 0,
  following: [{ id: 'n_wf_002', key: 'WF-002', title: 'Close', status: 'suggested' }], followingMore: 0,
  subflows: [{ id: 'n_ux_010', key: 'UX-010', title: 'Screens', steps: 2, status: 'confirmed' }], subflowsMore: 0,
  source: 'steps', listKey: null, broken: null, steps: [{ label: 'Receive' }, { label: 'Check', actor: 'clerk' }, { label: 'File' }],
  stepsCut: 0, transitionsCut: 0, dropped: 0, nodes: 6, total: 4, offset: 0, next: null, cut: null,
  groups: [{ at: 0, count: 1, deeper: 0, boxes: [box('n_ux_010', 'UX-010', { layer: 'L3', type: 'user_flow', steps: true, sub: true, edgeType: 'implements' })] },
    { at: 1, count: 2, deeper: 2, boxes: [box('n_us_010', 'US-010', { below: 2 }), box('n_us_020', 'US-020', { status: 'suggested' })] },
    { at: null, count: 1, deeper: 0, boxes: [box('n_br_001', 'BR-001', { layer: 'L1', type: 'business_rule' })] }] };
const STEPS = { node: { id: 'n_ux_010', key: 'UX-010', title: 'Screens', layer: 'L3', type: 'user_flow', lifecycle: 'draft', summary: null },
  source: 'steps', listKey: null, broken: null, flow: true, stepsCut: 0, transitionsCut: 0, cut: null, steps: [{ label: 'Open' }, { label: 'Fill' }] };
const PLAIN = { ...STEPS, node: { ...STEPS.node, id: 'n_us_010', key: 'US-010' }, source: 'none', steps: [], flow: false };
const nodeAnswer = (id) => ({ result: { node: { id, key: 'K-001', title: 'T', layer: 'L2', type: 'user_story', lifecycle: 'draft', revision: 1, hash: 'f'.repeat(64),
  content: { description: 'D.' } }, edges: [], references: { references: [] }, views: [], artifacts: [], impact: [],
contentSchema: { contentValidation: { status: 'valid' }, errors: [] } }, gui: { neighbors: {}, neighborSummaries: {}, suggestedNeighbors: [], cli: { node: `inspan get ${id}` } } });
const LAYERS = { layers: ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'].map((layer, i) => ({ layer, count: i === 2 ? 70 : 0, broken: 0, areaCount: i === 2 ? 1 : 0,
  areas: i === 2 ? [{ area: 'user_story', count: 70 }] : [], more: 0 })), cut: null };
const row = (id, key, layer = 'L2', more = {}) => ({ id, key, title: `${key} title`, layer, type: 'user_story', lifecycle: 'draft', steps: false, summary: null, ...more });
const AREA = { layer: 'L2', area: 'user_story', total: 70, offset: 0, next: PAGE, cut: null, rows: [row('n_us_010', 'US-010'), row('n_us_011', 'US-011', 'L2', { steps: true })] };

// The page around the screen: an address, its history, the requests and the notices.
function page(t, hash, answer) {
  const dom = installDom();
  const address = { hash };
  const written = [];
  globalThis.location = address;
  globalThis.history = {
    replaceState: (_s, _t, to) => { written.push(['replace', to]); address.hash = to; },
    pushState: (_s, _t, to) => { written.push(['push', to]); address.hash = to; },
  };
  const asked = [];
  const before = globalThis.fetch;
  globalThis.fetch = async (url) => {
    asked.push(url);
    const said = await answer(url);
    if (said && said.status) return { ok: false, status: said.status, json: async () => ({ error: { code: said.code, message: 'not here' } }) };
    return { ok: true, status: 200, json: async () => said };
  };
  t.after(() => { dom.remove(); globalThis.fetch = before; delete globalThis.location; delete globalThis.history; });
  const told = [];
  const opened = [];
  const root = dom.el('main');
  const screen = new StructureScreen(root, { layerNames: { L1: 'Business', L2: 'Requirements', L3: 'UX' }, toast: (text, kind) => told.push([text, kind]),
    openNode: (id) => opened.push(id) });
  return { root, screen, address, written, asked, told, opened };
}

const href = (el) => el.getAttribute('href');

test('the flows stand top to bottom as links, arrows to the flows after them, warnings marked, the Nodes on no flow last', async (t) => {
  const { root, screen, asked } = page(t, '#structure', () => ({ result: MAP, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure']);
  const toggle = root.querySelectorAll('nav.sv-toggle a');
  assert.deepEqual(toggle.map(href), ['#structure', '#structure/layers']);
  assert.deepEqual(toggle.map((a) => a.getAttribute('aria-current')), ['page', null]);
  const flows = root.querySelectorAll('ol.sv-chart > li.sv-flow > a');
  assert.deepEqual(flows.map(href), ['#structure/flow/n_wf_001', '#structure/flow/n_wf_002', '#structure/flow/n_wf_003']);
  assert.ok(flows[0].textContent.includes(S.stepCount(3)) && flows[0].textContent.includes('user_story 2'), 'steps and the Nodes by type');
  assert.equal(flows[1].querySelector('.sv-flag').textContent, S.brokenFlow);
  assert.equal(flows[2].querySelector('.sv-flag').textContent, S.droppedMark(2));
  const lines = root.querySelectorAll('svg.sv-lines path.sv-line');
  assert.deepEqual(lines.map((p) => p.getAttribute('class')), ['sv-line', 'sv-line suggested']);
  assert.equal(href(root.querySelector('a.sv-unassigned')), '#structure/unassigned');
  assert.equal(root.querySelector('a.sv-unassigned').textContent, S.unassigned(4));
  assert.equal(screen.route, '');
});

test('without a business flow the map says so, how one is added, and offers the layer view', async (t) => {
  const none = { flows: [], total: 0, offset: 0, next: null, nodes: 5, unassigned: 5, cut: null };
  const { root, screen } = page(t, '#structure', () => ({ result: none, gui: GUI }));
  await screen.show();
  const empty = root.querySelector('.sv-empty');
  assert.ok(empty.textContent.includes(S.noFlows) && empty.textContent.includes(S.noFlowsHint));
  assert.ok(empty.querySelector('button.cli').title.includes('inspan change steps.proposal.json --project /p'));
  assert.equal(href(empty.querySelector('.sv-list a')), '#structure/layers');
  assert.equal(root.querySelector('a.sv-unassigned').textContent, S.unassigned(5));
  assert.equal(root.querySelector('ol.sv-chart'), null);
});

test('a flow draws its steps with the Nodes of each step beside it, the whole-flow group, sub-flows and the flows before and after', async (t) => {
  const { root, screen, asked } = page(t, '#structure/flow/n_wf_001', () => ({ result: FLOW, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure/flow/n_wf_001']);
  const stations = root.querySelectorAll('ol.sv-chart li.sv-station');
  assert.equal(stations.length, 3);
  assert.ok(stations[1].textContent.includes('clerk'));
  assert.equal(stations[1].querySelector('.sv-at').textContent, S.atStep(2, 2));
  const boxes = root.querySelectorAll('ul.sv-nodes > li.sv-node');
  assert.deepEqual(boxes.map((li) => href(li.querySelector('a[data-id]'))),
    ['#structure/flow/n_wf_001/n_ux_010', '#structure/flow/n_wf_001/n_us_010', '#structure/flow/n_wf_001/n_us_020']);
  assert.ok(boxes[2].className.includes('suggested'));
  assert.equal(root.querySelectorAll('svg path.sv-tie').length, 3);
  assert.equal(root.querySelectorAll('svg path.sv-tie.suggested').length, 1);
  assert.equal(href(boxes[1].querySelector('a.sv-below')), '#structure/rests/n_wf_001/n_us_010@1', 'the deeper Nodes fold into a count that lists them');
  assert.equal(href(boxes[0].querySelector('a.sv-enter')), '#structure/flow/n_ux_010', 'a sub-flow can be entered');
  assert.deepEqual(root.querySelectorAll('.sv-whole li.sv-node a[data-id]').map(href), ['#structure/flow/n_wf_001/n_br_001']);
  assert.deepEqual(root.querySelectorAll('.sv-stubs.above a.sv-stub').map(href), ['#structure/flow/n_wf_000']);
  assert.deepEqual(root.querySelectorAll('.sv-stubs.below a.sv-stub').map(href), ['#structure/flow/n_wf_002']);
  assert.ok(root.querySelector('.sv-stubs.below li').className.includes('suggested'));
  assert.deepEqual(root.querySelectorAll('.sv-stubs.subs a.sv-stub').map(href), ['#structure/flow/n_ux_010']);
  assert.deepEqual(root.querySelectorAll('nav.sv-crumbs a').map(href), ['#structure']);
  assert.equal(href(root.querySelector('.sv-list a')), '#structure/rests/n_wf_001', 'the Node count of the flow lists its own rows');
  assert.equal(root.querySelector('.sv-pager'), null, 'one page: no pager');
  assert.equal(screen.route, 'flow/n_wf_001');
});

test('a sub-flow under two lanes names both above it; the trail goes through the first', async (t) => {
  const sub = { ...FLOW, flow: { ...FLOW.flow, id: 'n_ux_010', key: 'UX-010', layer: 'L3', type: 'user_flow', kind: 'sub' },
    parents: [{ id: 'n_wf_001', key: 'WF-001', title: 'Intake', status: 'confirmed' }, { id: 'n_wf_002', key: 'WF-002', title: 'Close', status: 'suggested' }],
    parentsMore: 1, previous: [], following: [], subflows: [], groups: [], total: 0 };
  const { root, screen } = page(t, '#structure/flow/n_ux_010', () => ({ result: sub, gui: GUI }));
  await screen.show();
  assert.deepEqual(root.querySelectorAll('.sv-stubs.above a.sv-stub').map(href), ['#structure/flow/n_wf_001', '#structure/flow/n_wf_002']);
  assert.ok(root.querySelector('.sv-stubs.above').textContent.includes(S.stubsMore(1)));
  assert.deepEqual(root.querySelectorAll('nav.sv-crumbs a').map(href), ['#structure', '#structure/flow/n_wf_001']);
  assert.equal(root.querySelector('.sv-stubs.below'), null, 'a sub-flow has no flows after it');
});

test('a Node of a flow opens in the side panel; with steps the centre draws them; the flow itself keeps the chart', async (t) => {
  const { root, screen, asked, written } = page(t, '#structure/flow/n_wf_001/n_ux_010', (url) => (url.startsWith('/api/structure/flow/')
    ? { result: FLOW, gui: GUI } : url.startsWith('/api/structure/node/') ? { result: STEPS, gui: GUI } : nodeAnswer('n_ux_010')));
  await screen.show();
  await settled();
  assert.deepEqual(asked.slice(0, 3), ['/api/structure/flow/n_wf_001', '/api/structure/node/n_ux_010', '/api/nodes/n_ux_010']);
  assert.equal(root.querySelector('aside.sv-drawer').hidden, false);
  assert.equal(screen.selected, 'n_ux_010');
  assert.equal(root.querySelectorAll('section.sv-steps li.sv-station').length, 2);
  assert.equal(href(root.querySelector('a.sv-back')), '#structure/flow/n_wf_001');
  assert.equal(href(root.querySelector('.sv-stepslinks a.sv-enter')), '#structure/flow/n_ux_010');
  await root.querySelector('aside.sv-drawer').fire('keydown', { key: 'Escape', preventDefault() {} });
  await screen.loading;
  assert.deepEqual(written, [['push', '#structure/flow/n_wf_001']]);
  assert.equal(root.querySelectorAll('ul.sv-nodes > li.sv-node').length, 3, 'the flow chart again');

  const own = page(t, '#structure/flow/n_wf_001/n_wf_001', (url) => (url.startsWith('/api/structure/flow/') ? { result: FLOW, gui: GUI }
    : url.startsWith('/api/structure/node/') ? { result: { ...STEPS, node: { ...STEPS.node, id: 'n_wf_001' } }, gui: GUI } : nodeAnswer('n_wf_001')));
  await own.screen.show();
  await settled();
  assert.equal(own.root.querySelectorAll('ul.sv-nodes > li.sv-node').length, 3, 'the flow\'s own steps are the chart already');
  assert.equal(own.root.querySelector('aside.sv-drawer').hidden, false);

  const plain = page(t, '#structure/flow/n_wf_001/n_us_010', (url) => (url.startsWith('/api/structure/flow/') ? { result: FLOW, gui: GUI }
    : url.startsWith('/api/structure/node/') ? { result: PLAIN, gui: GUI } : nodeAnswer('n_us_010')));
  await plain.screen.show();
  await settled();
  const on = plain.root.querySelector('li.sv-node.on > a');
  assert.equal(on.getAttribute('aria-current'), 'true', 'a Node without steps: the chart stays, its box marked');
});

test('a flow address that is no flow shows the flows and says so; boxes page without changing the address', async (t) => {
  const { screen, written, told, asked } = page(t, '#structure/flow/n_us_010', (url) => (url.startsWith('/api/structure/flow/')
    ? { status: 404, code: 'NOT_FOUND' } : { result: MAP, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure/flow/n_us_010', '/api/structure']);
  assert.deepEqual(written, [['replace', '#structure']]);
  assert.deepEqual(told, [[S.routeMiss.flow, 'info']]);

  const paged = { ...FLOW, total: 70, next: PAGE };
  const other = page(t, '#structure/flow/n_wf_001', (url) => ({ result: url.includes('offset=50') ? { ...paged, offset: 50, next: null } : paged, gui: GUI }));
  await other.screen.show();
  assert.equal(other.root.querySelector('.sv-page').textContent, S.page(1, 4, 70));
  await other.root.querySelectorAll('.sv-pager button')[1].click();
  await other.screen.loading;
  assert.equal(other.asked.at(-1), '/api/structure/flow/n_wf_001?offset=50');
  assert.equal(other.address.hash, '#structure/flow/n_wf_001', 'a page is not an address');
});

test('a number of a flow opens its list: the rows the server counted, each on what it rests, each opening in the side panel', async (t) => {
  const rests = { flow: { id: 'n_wf_001', key: 'WF-001', title: 'Intake' }, at: 1, box: { id: 'n_us_010', key: 'US-010', title: 'Story' },
    total: 2, offset: 0, next: null, cut: null,
    rows: [row('n_us_011', 'US-011', 'L2', { depth: 2, status: 'confirmed', edgeType: 'depends_on', fromKey: 'US-010' }),
      row('n_us_012', 'US-012', 'L2', { depth: 3, status: 'confirmed', edgeType: 'implements', fromKey: 'US-011' })] };
  const { root, screen, asked } = page(t, '#structure/rests/n_wf_001/n_us_010@1', () => ({ result: rests, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure/flow/n_wf_001/rests?at=1&box=n_us_010']);
  assert.equal(root.querySelector('h3').textContent, S.restsOnBox('US-010', 'WF-001'));
  assert.equal(root.querySelector('.sv-head .sub').textContent, S.restsSub(2));
  const links = root.querySelectorAll('ul.sv-rows a[data-id]');
  assert.deepEqual(links.map(href), ['#structure/rests/n_wf_001/n_us_010@1/n_us_011', '#structure/rests/n_wf_001/n_us_010@1/n_us_012']);
  assert.ok(links[1].textContent.includes(S.restsVia('US-011', 'implements', 'confirmed')));
  assert.deepEqual(root.querySelectorAll('nav.sv-crumbs a').map(href), ['#structure', '#structure/flow/n_wf_001']);
  assert.equal(screen.route, 'rests/n_wf_001/n_us_010@1');

  const whole = page(t, '#structure/rests/n_wf_001', () => ({ result: { ...rests, at: null, box: null }, gui: GUI }));
  await whole.screen.show();
  assert.deepEqual(whole.asked, ['/api/structure/flow/n_wf_001/rests']);
  assert.equal(whole.root.querySelector('h3').textContent, S.restsOnFlow('WF-001'));

  // A box the flow no longer has: the flow, and a notice.
  const gone = page(t, '#structure/rests/n_wf_001/n_us_099@1', (url) => (url.includes('/rests') ? { status: 404, code: 'NOT_FOUND' } : { result: FLOW, gui: GUI }));
  await gone.screen.show();
  assert.deepEqual(gone.asked, ['/api/structure/flow/n_wf_001/rests?at=1&box=n_us_099', '/api/structure/flow/n_wf_001']);
  assert.deepEqual(gone.written, [['replace', '#structure/flow/n_wf_001']]);
  assert.deepEqual(gone.told, [[S.routeMiss.box, 'info']]);
});

test('the Nodes on no flow are a list by layer, each opening in the side panel', async (t) => {
  const result = { total: 3, offset: 0, next: null, cut: null, rows: [row('n_fnd_001', 'FND-001', 'L0'), row('n_us_021', 'US-021'), row('n_zz_001', 'ZZ-001')] };
  const { root, screen } = page(t, '#structure/unassigned', () => ({ result, gui: GUI }));
  await screen.show();
  const groups = root.querySelectorAll('section.sv-group');
  assert.deepEqual(groups.map((g) => g.querySelector('h4').textContent), ['L0', 'L2 Requirements']);
  assert.deepEqual(groups[1].querySelectorAll('a[data-id]').map(href), ['#structure/unassigned/n_us_021', '#structure/unassigned/n_zz_001']);
  assert.deepEqual(root.querySelectorAll('nav.sv-crumbs a').map(href), ['#structure']);
});

test('the layer view lists types under each layer; a type lists its Nodes; an old layer address is replaced by the new one', async (t) => {
  const { root, screen, asked } = page(t, '#structure/layers', () => ({ result: LAYERS, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure/layers']);
  assert.deepEqual(root.querySelectorAll('nav.sv-toggle a').map((a) => a.getAttribute('aria-current')), [null, 'page']);
  const layers = root.querySelectorAll('ol.sv-layers > li.sv-layer');
  assert.equal(layers.length, 7);
  assert.deepEqual(layers[2].querySelectorAll('a.sv-chip').map(href), ['#structure/layers/L2/user_story']);
  assert.deepEqual(['.sv-lrest', 'li.sv-gap', 'svg'].map((sel) => root.querySelectorAll(sel).length), [0, 0, 0],
    'Nodes only: what rests on what is the flows\' to show');

  const old = page(t, '#structure/L2/user_story', () => ({ result: AREA, gui: GUI }));
  await old.screen.show();
  assert.deepEqual(old.written, [['replace', '#structure/layers/L2/user_story']]);
  assert.deepEqual(old.asked, ['/api/structure/area?layer=L2&area=user_story']);
  assert.deepEqual(old.root.querySelectorAll('ul.sv-rows a[data-id]').map(href), ['#structure/layers/L2/user_story/n_us_010', '#structure/layers/L2/user_story/n_us_011']);
  assert.ok(old.root.querySelectorAll('ul.sv-rows li')[1].querySelector('.sv-mark'), 'a Node with steps is marked');
  assert.deepEqual(old.root.querySelectorAll('nav.sv-crumbs a').map(href), ['#structure/layers', '#structure/layers/L2']);
  assert.equal(old.root.querySelector('.sv-page').textContent, S.page(1, 2, 70));
  assert.equal(old.screen.route, 'layers/L2/user_story');
});

test('a type or layer that is not there: the address names what is shown and a notice says what was not found', async (t) => {
  const layerPage = { layer: 'L2', count: 70, broken: 0, total: 1, offset: 0, next: null, areas: [{ area: 'user_story', count: 70 }], cut: null };
  const { root, screen, written, told, asked } = page(t, '#structure/layers/L2/gone_type', (url) => (url.startsWith('/api/structure/area')
    ? { status: 404, code: 'NOT_FOUND' } : { result: layerPage, gui: GUI }));
  await screen.show();
  assert.deepEqual(asked, ['/api/structure/area?layer=L2&area=gone_type', '/api/structure/layer/L2']);
  assert.deepEqual(written, [['replace', '#structure/layers/L2']]);
  assert.deepEqual(told, [[S.routeMiss.area, 'info']]);
  assert.deepEqual(root.querySelectorAll('ul.sv-arealist a.sv-chip').map(href), ['#structure/layers/L2/user_story']);

  const second = page(t, '#structure/layers/L9/user_story', () => ({ result: LAYERS, gui: GUI }));
  await second.screen.show();
  assert.deepEqual(second.written, [['replace', '#structure/layers']]);
  assert.deepEqual(second.told, [[S.routeMiss.layer, 'info']]);
  assert.deepEqual(second.asked, ['/api/structure/layers'], 'a layer that cannot be is never asked for');
});

test('a Node that is not there leaves its level on screen and the address without it; a changed model reads the side panel again', async (t) => {
  const { root, screen, written, told } = page(t, '#structure/layers/L2/user_story/n_gone_01', (url) => (url.startsWith('/api/structure/area')
    ? { result: AREA, gui: GUI } : { status: 404, code: 'NOT_FOUND' }));
  await screen.show();
  assert.deepEqual(written, [['replace', '#structure/layers/L2/user_story']]);
  assert.deepEqual(told, [[S.routeMiss.node, 'info']]);
  assert.equal(root.querySelector('aside.sv-drawer').hidden, true);
  assert.equal(screen.route, 'layers/L2/user_story');

  const again = page(t, '#structure/layers/L2/user_story/n_us_010', (url) => (url.startsWith('/api/structure/area') ? { result: AREA, gui: GUI }
    : url.startsWith('/api/structure/node/') ? { result: PLAIN, gui: GUI } : nodeAnswer('n_us_010')));
  await again.screen.show();
  await settled();
  const before = again.asked.filter((url) => url === '/api/nodes/n_us_010').length;
  again.screen.reset();
  await again.screen.show(true);
  await settled();
  assert.equal(again.asked.filter((url) => url === '/api/nodes/n_us_010').length, before + 1, 'the side panel is read again');
});

test('a step with more Node boxes than STEP_FOLD shows the first ones and a box that unfolds the rest; unfolded, a box folds them again', async (t) => {
  const many = Array.from({ length: STEP_FOLD + 4 }, (_, i) => box(`n_api_${String(i).padStart(3, '0')}`, `API-${i}`, { layer: 'L4', type: 'api_contract' }));
  const folded = foldGroups([{ at: 0, count: many.length, deeper: 0, boxes: many }, { at: null, count: 1, deeper: 0, boxes: many }]);
  assert.equal(folded[0].boxes.length, STEP_FOLD);
  assert.deepEqual(folded[0].boxes.at(-1), { more: many.length - (STEP_FOLD - 1) });
  assert.equal(folded[1].boxes.length, many.length, 'the whole-flow group is a list, not folded here');
  assert.deepEqual(foldGroups(folded.slice(0, 0)), []);
  assert.deepEqual(foldGroups([{ at: 0, boxes: many }], new Set([0]))[0].boxes.at(-1), { fold: true });
  const answer = { ...FLOW, groups: [{ at: 0, count: many.length, deeper: 0, boxes: many }] };
  const { root, screen } = page(t, '#structure/flow/n_wf_001', () => ({ result: answer, gui: GUI }));
  await screen.show();
  let boxes = root.querySelectorAll('ul.sv-nodes > li.sv-node');
  assert.equal(boxes.length, STEP_FOLD);
  assert.equal(root.querySelectorAll('svg path.sv-tie').length, STEP_FOLD - 1, 'the unfolding box has no tie');
  const more = boxes.at(-1).querySelector('button');
  assert.equal(more.textContent, S.moreAtStep(many.length - (STEP_FOLD - 1)));
  assert.equal(more.getAttribute('aria-expanded'), 'false');
  more.click();
  boxes = root.querySelectorAll('ul.sv-nodes > li.sv-node');
  assert.equal(boxes.length, many.length + 1);
  const fold = boxes.at(-1).querySelector('button');
  assert.equal(fold.textContent, S.foldStep);
  fold.click();
  assert.equal(root.querySelectorAll('ul.sv-nodes > li.sv-node').length, STEP_FOLD);
});
