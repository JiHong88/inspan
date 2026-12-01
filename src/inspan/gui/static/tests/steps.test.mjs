import assert from 'node:assert/strict';
import test from 'node:test';

import { STEPS_PANELS, arrowLayout, dependentGroups, dependentPath, dependentTotal, droppedTransitions, fitText, labelBox, labelText, labelWidth, laneArrows,
  laneOrder, layerCounts, parseStepsRoute, routeMiss, stationScroll, stationText, stepFiles, stepMoves, stepRows, stepWaves, stepsRoute, titleTooltip, unfollowed,
  StepsScreen } from '../steps.mjs';
import { restore } from '../panels.mjs';
import * as en from '../strings.en.mjs';
import { installDom } from './fake-dom.mjs';

// a ← b ← c (b depends on a, c on b), d stands alone, e and f depend on each other.
const lane = (nodeId, key, next = []) => ({ nodeId, key, next: next.map((id) => ({ nodeId: id, status: 'confirmed' })) });

test('lanes follow their depends_on order, keep key order for ties and still list a cycle', () => {
  const flows = [lane('c', 'DOM-010'), lane('b', 'DOM-002', ['c']), lane('a', 'DOM-009', ['b']), lane('d', 'DOM-001'),
    lane('e', 'DOM-020', ['f']), lane('f', 'DOM-003', ['e'])];
  assert.deepEqual(laneOrder(flows).map((f) => f.nodeId), ['d', 'a', 'b', 'c', 'f', 'e']);
  assert.deepEqual(laneOrder([lane('x', 'DOM-2', ['gone']), lane('y', 'DOM-10')]).map((f) => f.nodeId), ['x', 'y'],
    'a next lane that is not drawn is ignored; DOM-2 sorts before DOM-10');
});

test('a station shows its label, person, system and result, and puts the rest in its tooltip', () => {
  const t = stationText({ path: '/content/steps/0', label: 'Open the case', actor: 'detective', result: 'one row',
    extra: { note: 'draft', when: { day: 1 } } }, 0);
  assert.deepEqual([t.label, t.actor, t.system, t.result], ['Open the case', 'detective', null, 'one row']);
  assert.equal(t.title, 'Open the case\nwho: detective\nresult: one row\nnote: draft\nwhen: {"day":1}');
  assert.equal(stationText({ path: '/content/steps/items/2', label: null }, 2).label, 'Step 3', 'an object without a label text');
});

const steps = (n) => Array.from({ length: n }, (_, i) => ({ path: `/content/steps/${i}`, label: `s${i}` }));

test('steps play in order from the picked one, links at a step light with it, the rest at the end', () => {
  const flow = { source: 'steps', steps: steps(4), next: [{ nodeId: 'later', status: 'suggested' }],
    links: [{ edgeId: 'e_at2', at: '/content/steps/2' }, { edgeId: 'e_flow', at: null }, { edgeId: 'e_at0', at: '/content/steps/0' }] };
  assert.deepEqual(laneArrows(flow).map((a) => a.id), ['seq:1', 'seq:2', 'seq:3']);
  const waves = stepWaves(flow, 1);
  assert.deepEqual(waves.map((w) => w.stations), [['/content/steps/1'], ['/content/steps/2'], ['/content/steps/3'], []]);
  assert.deepEqual(waves.map((w) => w.arrows), [[], ['seq:2'], ['seq:3'], []]);
  assert.deepEqual(waves[1].links, ['e_at2']);
  assert.deepEqual(waves[3], { stations: [], arrows: [], links: ['e_flow'], next: ['later'] });
  assert.ok(!waves.flatMap((w) => w.links).includes('e_at0'), 'a step before the start is not played');
});

test('a state machine spreads along its transitions; unknown states are not drawn', () => {
  const flow = { source: 'transitions', steps: ['todo', 'doing', 'done', 'held'].map((s, i) => ({ path: `/content/states/${i}`, label: s })),
    states: ['todo', 'doing', 'done', 'held'],
    transitions: [{ from: 'todo', to: 'doing', path: '/content/transitions/0' }, { from: 'todo', to: 'held', path: '/content/transitions/1' },
      { from: 'doing', to: 'done', path: '/content/transitions/2' }, { from: 'held', to: 'todo', path: '/content/transitions/3' },
      { from: 'done', to: 'archived', path: '/content/transitions/4' }],
    links: [], next: [] };
  assert.deepEqual(laneArrows(flow).map((a) => [a.from, a.to]), [[0, 1], [0, 3], [1, 2], [3, 0]]);
  const waves = stepWaves(flow, 0);
  assert.deepEqual(waves.map((w) => w.stations), [['/content/states/0'], ['/content/states/1', '/content/states/3'], ['/content/states/2']]);
  assert.deepEqual(waves[1].arrows, ['/content/transitions/0', '/content/transitions/1']);
  assert.deepEqual(stepWaves(flow, 3).map((w) => w.stations.length), [1, 1, 1, 1], 'held → todo → doing → done');
});

test('a transition to a state that is not defined is counted, not silently dropped', () => {
  const flow = { source: 'transitions', states: ['a', 'b'], steps: ['a', 'b'].map((l, i) => ({ path: `/content/states/${i}`, label: l })),
    transitions: [{ from: 'a', to: 'b', path: '/content/transitions/0' }, { from: 'b', to: 'gone', condition: 'never', path: '/content/transitions/1' },
      { from: 'nowhere', to: 'a', path: '/content/transitions/2' }] };
  assert.deepEqual(laneArrows(flow).map((a) => a.id), ['/content/transitions/0']);
  assert.deepEqual(droppedTransitions(flow).map((t) => [t.from, t.to]), [['b', 'gone'], ['nowhere', 'a']]);
  assert.deepEqual(droppedTransitions({ ...flow, transitions: flow.transitions.slice(0, 1) }), []);
  assert.deepEqual(droppedTransitions({ source: 'steps', steps: [] }), [], 'only a state machine has transitions');
});

test('a title tooltip gives the whole key and title first, then the description', () => {
  assert.equal(titleTooltip({ key: 'DOM-021', title: 'A long title that the lane cuts', description: 'Steps and owners' }),
    'DOM-021 A long title that the lane cuts\nSteps and owners');
  assert.equal(titleTooltip({ key: 'DOM-016', title: 'Keep for five years', description: null }), 'DOM-016 Keep for five years');
  assert.equal(titleTooltip({ key: 'n_broken', title: null }), 'n_broken');
});

// A state machine as /api/steps sends it: transitions as [from, to, condition?].
const machine = (states, transitions) => ({ source: 'transitions', states, steps: states.map((label, i) => ({ path: `/content/states/${i}`, label })),
  transitions: transitions.map(([from, to, condition], i) => ({ from, to, condition: condition ?? null, path: `/content/transitions/${i}` })) });

// Every pair of label boxes that share a place, and every label that leaves the drawing or covers a station.
function labelClashes(flow, height) {
  const laid = arrowLayout(flow, height);
  const width = flow.steps.length * (156 + laid.gap) - laid.gap;
  const labels = [...laid.paths.values()].filter((p) => p.label).map((p) => ({ ...labelBox(p.label), full: p.label.full }));
  const hit = (a, b) => Math.min(a.right, b.right) > Math.max(a.left, b.left) && Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top);
  const stations = flow.steps.map((_, i) => ({ left: i * (156 + laid.gap), right: i * (156 + laid.gap) + 156, top: laid.top, bottom: laid.top + height }));
  const out = [];
  labels.forEach((a, i) => {
    for (const b of labels.slice(i + 1)) if (hit(a, b)) out.push(`${a.full} x ${b.full}`);
    if (a.left < 0 || a.right > width || a.top < 0 || a.bottom > laid.top + height + laid.bottom) out.push(`${a.full} leaves the drawing`);
    if (stations.some((st) => hit(a, st))) out.push(`${a.full} covers a station`);
  });
  return { laid, labels, clashes: out };
}

test('two transitions between the same two states get a line and a label each', () => {
  const flow = machine(['a', 'b'], [['a', 'b', 'scan the barcode'], ['a', 'b', 'a manager assigns it']]);
  const { laid, labels, clashes } = labelClashes(flow, 40);
  const [one, two] = ['/content/transitions/0', '/content/transitions/1'].map((id) => laid.paths.get(id));
  assert.notEqual(one.d, two.d, 'side by side, not on top of each other');
  assert.equal(one.label.x, two.label.x, 'both over the same gap');
  assert.ok(two.label.y - one.label.y >= 15, 'a label line apart');
  assert.equal(labels.length, 2);
  assert.deepEqual(clashes, []);
  assert.deepEqual([laid.top, laid.bottom], [4, 4], 'no arcs: no extra room');
});

test('no two transition labels share a place, whatever joins the same or neighbouring states', () => {
  const busy = machine(['new', 'checking', 'held', 'done', 'cancelled'], [
    ['new', 'checking', '검수 시작 (바코드 스캔)'], ['new', 'checking', '관리자 수동 배정'],
    ['checking', 'held', '수량 불일치 발견'], ['checking', 'held', '파손 의심으로 사진 첨부'],
    ['checking', 'done', '검수 통과'], ['new', 'done', '무검수 통과 화주'], ['held', 'done', '재검수 통과'],
    ['new', 'cancelled', '입고 취소 요청 승인'], ['checking', 'cancelled', '화주 반려'], ['held', 'cancelled', '보류 7일 초과 자동 취소'],
    ['held', 'checking', '재검수 요청'], ['held', 'checking', '담당자 변경 후 재개'], ['done', 'new', '반품 재입고'],
    ['held', 'held', '추가 확인 대기'], ['held', 'held', '화주 회신 대기'], ['checking', 'checking', '부분 검수 저장'],
    ['cancelled', 'cancelled', '취소 사유 수정 가능'], ['new', 'new', '접수 메모 수정']]);
  for (const height of [40, 56, 88]) {
    const { labels, clashes } = labelClashes(busy, height);
    assert.equal(labels.length, 18, 'every condition keeps its label');
    assert.deepEqual(clashes, [], `station height ${height}`);
  }
  const wide = machine(['OPEN', 'WORKING', 'DONE'], [['OPEN', 'DONE', 'WWWWWW MMMMMM closed without work'], ['OPEN', 'DONE', 'duplicate order merged'],
    ['DONE', 'OPEN', 'reopened'], ['DONE', 'OPEN', 'REOPENED BY MANAGER WITH A VERY LONG REASON TEXT'], ['DONE', 'WORKING'], ['WORKING', 'DONE', 'ok']]);
  assert.deepEqual(labelClashes(wide, 40).clashes, []);
  // The same jump twice: one arc inside the other, each label over its own top.
  const { laid } = labelClashes(wide, 40);
  const [inner, outer] = ['/content/transitions/0', '/content/transitions/1'].map((id) => laid.paths.get(id));
  assert.notEqual(inner.d, outer.d);
  assert.ok(Math.abs(inner.label.y - outer.label.y) >= 15);
});

test('more arrows in one gap than the station is high for share one counting label', () => {
  const flow = machine(['a', 'b'], [['a', 'b', 'first'], ['a', 'b', 'second'], ['a', 'b'], ['a', 'b', 'fourth']]);
  const { laid, labels, clashes } = labelClashes(flow, 40);
  assert.equal(labels.length, 1);
  assert.deepEqual([labels[0].full, laid.paths.get('/content/transitions/0').label.count], ['first\nsecond\nfourth', 3]);
  assert.equal(labelText(laid.paths.get('/content/transitions/0').label), '3 conditions');
  assert.ok(labels[0].right - labels[0].left > 40, 'the counting label has a box of its own');
  assert.equal(new Set([...laid.paths.values()].map((p) => p.d)).size, 4, 'every arrow keeps its own line');
  assert.deepEqual(clashes, []);
  assert.equal(labelClashes(flow, 88).labels.length, 3, 'a higher station has room for a label per line');
});

test('lanes without labels keep their plain arrows and low arcs', () => {
  const plain = arrowLayout({ source: 'steps', steps: steps(3) }, 40);
  assert.deepEqual([plain.gap, plain.top, plain.bottom], [34, 4, 4]);
  assert.deepEqual([...plain.paths.values()].map((p) => [p.d, p.label]), [['M156 24 L190 24', null], ['M346 24 L380 24', null]]);
  const bare = arrowLayout(machine(['a', 'b', 'c'], [['a', 'b'], ['a', 'c'], ['c', 'a'], ['b', 'b']]), 40);
  assert.deepEqual([bare.gap, bare.top, bare.bottom], [34, 30, 30]);
  assert.ok([...bare.paths.values()].every((p) => p.label === null));
  const oneSide = arrowLayout(machine(['a', 'b', 'c'], [['a', 'c', 'skip'], ['c', 'a']]), 40);
  assert.deepEqual([oneSide.top, oneSide.bottom], [26, 30], 'a labelled side takes a label line, the other keeps the low arc');
});

test('a label is cut to its room by a width guess that leans wide', () => {
  assert.ok(labelWidth('WWWW') > labelWidth('iiii') * 2);
  assert.ok(labelWidth('검수') > labelWidth('ab'));
  assert.equal(fitText('ok', 90), 'ok');
  const cut = fitText('REOPENED BY MANAGER WITH A VERY LONG REASON TEXT', 90);
  assert.ok(cut.endsWith('…') && labelWidth(cut) <= 90, cut);
});

test('a lane without steps plays only its links and next lanes', () => {
  assert.deepEqual(stepWaves({ source: 'none', steps: [], links: [{ edgeId: 'e1', at: null }], next: [] }),
    [{ stations: [], arrows: [], links: ['e1'], next: [] }]);
  assert.deepEqual(stepWaves({ source: 'none', steps: [], links: [], next: [] }), []);
});

// lane ← a (L4) ← b (L6) ← c (L6); d (L4) rests on the lane too; x has no Node record.
const rows = [
  { nodeId: 'a', depth: 1, from: 'lane' }, { nodeId: 'd', depth: 1, from: 'lane' },
  { nodeId: 'b', depth: 2, from: 'a' }, { nodeId: 'c', depth: 3, from: 'b' }, { nodeId: 'x', depth: 2, from: 'd' },
];
const nodes = { a: { layer: 'L4' }, d: { layer: 'L4' }, b: { layer: 'L6' }, c: { layer: 'L6' } };

test('dependent Nodes group by depth, nearest first, with layer counts L0 → L6 then the rest', () => {
  const groups = dependentGroups([...rows].reverse(), nodes);
  assert.deepEqual(groups.map((g) => [g.depth, g.rows.map((r) => r.nodeId)]), [[1, ['d', 'a']], [2, ['x', 'b']], [3, ['c']]]);
  assert.deepEqual(groups[1].layers, [{ layer: 'L6', n: 1 }, { layer: '', n: 1 }]);
  assert.deepEqual(layerCounts(rows, nodes), [{ layer: 'L4', n: 2 }, { layer: 'L6', n: 2 }, { layer: '', n: 1 }]);
  assert.deepEqual(dependentGroups([], nodes), []);
});

test('the path to a dependent Node runs from depth 1 down to it and stops on a loop', () => {
  assert.deepEqual(dependentPath(rows, 'c').map((r) => r.nodeId), ['a', 'b', 'c']);
  assert.deepEqual(dependentPath(rows, 'd').map((r) => r.nodeId), ['d']);
  assert.deepEqual(dependentPath(rows, 'gone'), []);
  const loop = [{ nodeId: 'p', from: 'q' }, { nodeId: 'q', from: 'p' }];
  assert.deepEqual(dependentPath(loop, 'p').map((r) => r.nodeId), ['q', 'p']);
});

test('the steps side panel has its own width range and starts shown', () => {
  assert.deepEqual(Object.keys(STEPS_PANELS), ['right']);
  assert.deepEqual(restore(null, STEPS_PANELS), { right: { width: 380, hidden: false } });
  assert.deepEqual(restore('{"right":{"width":9999,"hidden":true},"left":{"width":10}}', STEPS_PANELS), { right: { width: 760, hidden: true } });
});

test('a step lists the arrows in and out: neighbours for steps, transitions with conditions for states', () => {
  const seq = { source: 'steps', steps: steps(3) };
  assert.deepEqual(stepMoves(seq, 1), { into: [{ index: 0, label: 's0', condition: null, self: false }],
    out: [{ index: 2, label: 's2', condition: null, self: false }] });
  assert.deepEqual(stepMoves(seq, 0).into, [], 'the first step has nothing before it');
  const sm = { source: 'transitions', states: ['a', 'b', 'c'], steps: ['a', 'b', 'c'].map((l, i) => ({ path: `/content/states/${i}`, label: l })),
    transitions: [{ from: 'a', to: 'b', condition: 'go', path: '/content/transitions/0' }, { from: 'c', to: 'b', path: '/content/transitions/1' },
      { from: 'b', to: 'b', condition: 'wait', path: '/content/transitions/2' }] };
  const b = stepMoves(sm, 1);
  assert.deepEqual(b.into.map((m) => [m.label, m.condition]), [['a', 'go'], ['c', null]]);
  assert.deepEqual(b.out, [{ index: 1, label: 'b', condition: 'wait', self: true }], 'a state that stays is listed once, as out');
});

test('a step lists its own walk: a Node under two steps shows at both, whatever the lane-wide list says', () => {
  // x (step 2) and z (step 3) both carry x2; the lane-wide list names x2 once, under x.
  const flow = {
    dependents: [{ nodeId: 'x', depth: 1, at: '/content/steps/1' }, { nodeId: 'z', depth: 1, at: '/content/steps/2' }, { nodeId: 'y', depth: 1, at: null },
      { nodeId: 'x2', depth: 2, from: 'x' }],
    stepDependents: {
      '/content/steps/1': { rows: [{ nodeId: 'x', depth: 1, status: 'confirmed' }, { nodeId: 'x2', depth: 2, from: 'x' }], cut: 0, layers: [{ layer: 'L4', n: 2 }] },
      '/content/steps/2': { rows: [{ nodeId: 'z', depth: 1, status: 'confirmed' }, { nodeId: 'y', depth: 2, from: 'z' }, { nodeId: 'x2', depth: 2, from: 'z' }],
        cut: 4, layers: [{ layer: 'L4', n: 7 }] },
    },
  };
  assert.deepEqual(stepRows(flow, '/content/steps/1').rows.map((r) => r.nodeId), ['x', 'x2']);
  const at3 = stepRows(flow, '/content/steps/2');
  assert.deepEqual(at3.rows.map((r) => [r.nodeId, r.from]), [['z', undefined], ['y', 'z'], ['x2', 'z']], 'also a flow-level link (y) that rests on z');
  assert.deepEqual([at3.cut, at3.layers], [4, [{ layer: 'L4', n: 7 }]]);
  assert.deepEqual(stepRows(flow, '/content/steps/0'), { rows: [], cut: 0, layers: null }, 'no link points at this step');
  assert.deepEqual(stepRows({ dependents: flow.dependents }, '/content/steps/1').rows, [], 'never rebuilt from the lane-wide rows');
  assert.deepEqual(dependentTotal(at3.rows, at3.cut), { shown: 3, total: 7 });
  assert.deepEqual(dependentTotal(null), { shown: 0, total: 0 });
});

test('the panel of a step draws that step\'s own walk: its deeper Nodes, its count past the cap, its files', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  // The lane-wide list gives each Node one place: x2 under x (step 2), nothing below z (step 3).
  const row = (nodeId, depth, extra = {}) => ({ nodeId, depth, status: 'confirmed', edgeType: 'implements', edges: [`e_${nodeId}`], ...extra });
  const lane = {
    nodeId: 'lane', key: 'DOM-001', title: 'Outbound', source: 'steps', steps: steps(3),
    dependents: [row('x', 1, { at: '/content/steps/1', from: 'lane' }), row('z', 1, { at: '/content/steps/2', from: 'lane' }),
      row('y', 1, { at: null, from: 'lane' }), row('x2', 2, { from: 'x' })],
    stepDependents: {
      '/content/steps/1': { rows: [row('x', 1, { at: '/content/steps/1', from: 'lane' }), row('x2', 2, { from: 'x' })], cut: 0, layers: null },
      '/content/steps/2': { rows: [row('z', 1, { at: '/content/steps/2', from: 'lane' }), row('y', 2, { from: 'z' }), row('x2', 2, { from: 'z' })],
        cut: 4, layers: [{ layer: 'L4', n: 5 }, { layer: 'L6', n: 2 }] },
    },
    files: [{ path: 'src/z.py', relation: 'implements', direct: false, at: null, via: ['z', 'x'] },
      { path: 'src/x.py', relation: 'implements', direct: false, at: null, via: ['x'] }],
  };
  const screen = Object.create(StepsScreen.prototype);
  Object.assign(screen, { layerNames: {}, opened: new Set(), focus: { child: null, step: 2 },
    nodes: { x: { key: 'API-001', layer: 'L4' }, z: { key: 'API-002', layer: 'L4' }, y: { key: 'FEAT-001', layer: 'L6' }, x2: { key: 'FEAT-002', layer: 'L6' } } });
  const stepLabel = new Map(lane.steps.map((step, i) => [step.path, `${i + 1}. ${step.label}`]));
  const panel = (index) => {
    const box = dom.el('div');
    box.append(...screen.stepPanel(lane, null, index, stepLabel).flat(Infinity).filter(Boolean));
    return box;
  };
  const drawn = (box) => box.querySelectorAll('li.sdep').map((li) => [li.dataset.node, li.dataset.depth]);
  const counts = (box) => box.querySelectorAll('h5 small').map((small) => small.textContent.trim());

  const third = panel(2);
  assert.deepEqual(drawn(third), [['z', '1'], ['y', '2'], ['x2', '2']], 'what rests on step 3 through z, not only the Node linked to it');
  assert.equal(counts(third)[2], '7', 'three listed and four past the cap');
  assert.deepEqual(third.querySelectorAll('.slayers')[0].querySelectorAll('.pill.layer b').map((b) => b.textContent.trim()), ['5', '2'],
    'past the cap the layer counts are the server\'s, for every Node');
  assert.equal(third.querySelector('.scut').textContent, en.S.steps.cutTop(3, 7));
  assert.deepEqual(third.querySelectorAll('.sfiles code').map((code) => code.textContent), ['src/z.py'], 'a file through a Node of this step');
  assert.equal(third.querySelector('.sfiles small').textContent, `implements · ${en.S.steps.via(1)}`, 'via counts this step\'s Nodes only');

  const second = panel(1);
  assert.deepEqual(drawn(second), [['x', '1'], ['x2', '2']]);
  assert.deepEqual([counts(second)[2], second.querySelector('.scut')], ['2', null]);
  assert.deepEqual(second.querySelectorAll('.sfiles code').map((code) => code.textContent), ['src/z.py', 'src/x.py']);

  const first = panel(0);
  assert.deepEqual([drawn(first), counts(first)[2]], [[], '0']);
  assert.ok(first.textContent.includes(en.S.steps.noStepLinks(3)), 'no link points at step 1; the flow\'s three direct links are named');
});

test('with another tab\'s address open a steps route is not opened: nothing is picked, written or said', (t) => {
  const address = { hash: '' };
  const written = [];
  globalThis.location = address;
  globalThis.history = { replaceState: (_state, _title, hash) => { written.push(hash); address.hash = hash; } };
  t.after(() => { delete globalThis.location; delete globalThis.history; });
  const told = [];
  const picks = [];
  const screen = Object.create(StepsScreen.prototype);
  // select() is the screen's own pick (drawn lanes); here it only records and keeps what a lane is.
  Object.assign(screen, { selected: null, focus: { child: null, step: null }, toast: (text, kind) => told.push([text, kind]),
    select(id, options) { picks.push([id, options]); this.selected = id === 'n_lane' ? id : null; } });

  // The answer of /api/steps came after the viewer opened a Node on the flow map or an overview drawer.
  for (const [hash, parts] of [['#flow/n_node', ['n_node']], ['#flow/n_lane', ['n_lane']], ['#overview/n_node', ['n_node']], ['#flow', []], ['#stepsx/n_node', ['n_node']]]) {
    address.hash = hash;
    screen.openRoute(parts, { push: false, scroll: true });
    assert.deepEqual([address.hash, picks, written, told], [hash, [], [], []], hash);
  }
  // On the steps tab a lane that is not there is said and the address follows what is shown …
  address.hash = '#steps/n_node';
  screen.openRoute(['n_node'], { push: false });
  assert.deepEqual(picks, [['n_node', { push: false, child: null, step: null }]]);
  assert.deepEqual([address.hash, written, told], ['#steps', ['#steps'], [[en.S.steps.routeMiss.lane, 'info']]]);
  // … and one that is there opens without a word.
  address.hash = '#steps/n_lane';
  screen.openRoute(['n_lane'], { push: false });
  assert.deepEqual([screen.selected, address.hash, written.length, told.length], ['n_lane', '#steps/n_lane', 1, 1]);
});

test('files at a step: bound there, or through a confirmed Node of that step; via counts those Nodes only', () => {
  const rows = [{ nodeId: 'x', depth: 1, status: 'confirmed' }, { nodeId: 's', depth: 1, status: 'suggested' }, { nodeId: 'x2', depth: 2, status: 'confirmed', from: 'x' }];
  const files = [{ path: 'a.py', direct: true, at: '/content/steps/1', via: [] }, { path: 'b.py', direct: false, at: null, via: ['x', 'y'] },
    { path: 'c.py', direct: false, at: null, via: ['y'] }, { path: 'd.py', direct: true, at: '/content/steps/2', via: ['x'] },
    { path: 'e.py', direct: false, at: null, via: ['s', 'x2'] }, { path: 'f.py', direct: true, at: null, via: [] }];
  const found = stepFiles(files, '/content/steps/1', rows);
  assert.deepEqual(found.map((f) => [f.path, f.direct, f.via, f.at]), [
    ['a.py', true, [], '/content/steps/1'],
    ['b.py', false, ['x'], null], // y is a flow-level link: not counted at this step
    ['d.py', false, ['x'], null], // bound to the flow at another step, here only through x
  ]);
  assert.deepEqual(files[1].via, ['x', 'y'], 'the flow rows are not changed');
  assert.deepEqual(stepFiles(files, '/content/steps/0', []), []);
});

test('only a lane that could not be followed hides what rests on it', () => {
  assert.equal(unfollowed({ broken: null }), null);
  assert.equal(unfollowed({ broken: { code: 'STEPS_SHAPE', message: 'x' } }), null, 'unreadable steps: the links are followed and listed');
  assert.equal(unfollowed({ broken: { code: 'BROKEN_RECORD', message: 'x', unfollowed: 0 } }), 0, 'not followed, even with no Edge into it');
  assert.equal(unfollowed({ broken: { code: 'UNREADABLE', message: 'x', unfollowed: 5 } }), 5);
});

test('a link whose Edge watches two steps lights at both', () => {
  const flow = { source: 'steps', steps: steps(3), next: [],
    links: [{ edgeId: 'e_two', at: '/content/steps/0', ats: ['/content/steps/0', '/content/steps/2'] }, { edgeId: 'e_old', at: '/content/steps/1' }] };
  assert.deepEqual(stepWaves(flow, 0).map((w) => w.links), [['e_two'], ['e_old'], ['e_two']]);
});

test('a picked station off the row scrolls to the row start with a lead; one in view stays put', () => {
  const row = { scrollLeft: 0, clientWidth: 980, scrollWidth: 1296 }; // 7 stations of 156 px, 34 px apart
  assert.equal(stationScroll(row, 6 * 190, 156), 316, 'station 7: as far as the row scrolls');
  assert.equal(stationScroll(row, 5 * 190, 156), 316, 'station 6 is cut at the right edge: 950 - 34 = 916, capped at the end');
  assert.equal(stationScroll({ ...row, scrollWidth: 4000 }, 5 * 190, 156), 916, 'the station at the start, one gap of the step before it');
  assert.equal(stationScroll(row, 4 * 190, 156), 0, 'station 5 is in view: no scroll');
  assert.equal(stationScroll({ ...row, scrollLeft: 316 }, 0, 156), 0, 'back to station 1 from the end');
  assert.equal(stationScroll({ ...row, scrollLeft: 316 }, 2 * 190, 156), 316, 'in view after a scroll');
  assert.equal(stationScroll({ scrollLeft: 0, clientWidth: 0, scrollWidth: 0 }, 950, 156), 0, 'a hidden row (folded or another tab) is left alone');
});

test('the steps hash names a lane, a child and a step number; a bare lane still works', () => {
  assert.deepEqual(parseStepsRoute(['n_lane']), { lane: 'n_lane', child: null, step: null });
  assert.deepEqual(parseStepsRoute(['n_lane', '3']), { lane: 'n_lane', child: null, step: 2 });
  assert.deepEqual(parseStepsRoute(['n_lane', 'n_kid']), { lane: 'n_lane', child: 'n_kid', step: null });
  assert.deepEqual(parseStepsRoute(['n_lane', 'n_kid', '1']), { lane: 'n_lane', child: 'n_kid', step: 0 });
  assert.deepEqual(parseStepsRoute([]), { lane: null, child: null, step: null });
  assert.equal(parseStepsRoute(['n_lane', '0']).step, null, 'steps count from 1');
  for (const r of [{ lane: 'n_lane', child: null, step: 2 }, { lane: 'n_lane', child: 'n_kid', step: 0 }, { lane: 'n_lane', child: null, step: null }]) {
    assert.deepEqual(parseStepsRoute(stepsRoute(r).split('/')), r);
  }
  assert.equal(stepsRoute({ lane: null }), '');
});

test('an address that names a lane, child or step that is not there is told apart from one that is shown', () => {
  const shown = { lane: 'n_lane', child: null, step: null };
  assert.equal(routeMiss(parseStepsRoute(['n_lane']), shown), null);
  assert.equal(routeMiss(parseStepsRoute(['n_lane', '99']), shown), 'step', 'out of range: the whole flow is shown');
  assert.equal(routeMiss(parseStepsRoute(['n_lane', 'n_notachild', '2']), shown), 'child', 'the lane is shown, not its step 2');
  assert.equal(routeMiss(parseStepsRoute(['n_gone', '2']), { lane: null, child: null, step: null }), 'lane');
  assert.equal(routeMiss(parseStepsRoute(['n_lane', 'n_kid', '9']), { lane: 'n_lane', child: 'n_kid', step: null }), 'step');
  assert.equal(routeMiss(parseStepsRoute(['n_lane', 'n_kid', '2']), { lane: 'n_lane', child: 'n_kid', step: 1 }), null);
  assert.equal(routeMiss(parseStepsRoute([]), { lane: null, child: null, step: null }), null);
});

test('a lane without steps offers one line that checks, compiles, prepares and applies the Proposal', () => {
  installDom();
  const screen = Object.create(StepsScreen.prototype);
  const change = "inspan change steps.proposal.json --project '/work/app'";
  Object.assign(screen, { cli: { list: 'inspan list --layer L1 --summary', change }, toast: () => {} });
  const body = screen.drawBody({ nodeId: 'n_wf', key: 'WF-001', steps: [], rules: 2 }, 'n_wf');
  const button = body.querySelector('button.cli');
  assert.equal(button.textContent, 'inspan change steps.proposal.json', 'the label leaves out --project');
  assert.ok(button.getAttribute('title').endsWith(change), 'the whole line is what is copied');
  assert.match(en.S.steps.addSteps, /one line/);
});
