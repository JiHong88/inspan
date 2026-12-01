import assert from 'node:assert/strict';
import test from 'node:test';

import { CARD_ROWS, attentionLines, capped, closesDrawer, fileLabel, fitLabel, gapWords, ladderRows, traceCounts,
  LABEL_GAP } from '../overview.mjs';
import { S } from '../i18n.mjs';

const features = [
  { id: 'f1', counts: { L0: 1, L1: 1, L3: 1 } },
  { id: 'f2', counts: { L0: 1, L1: 1, L3: 1 } },
  { id: 'f3', counts: { L0: 1, L1: 1 } },
];

test('a trace row counts the Nodes per layer the answer gives, skips empty layers, keeps L6 only when counted', () => {
  const sizes = { L0: 1, L1: 2, L2: 0, L3: 2, L4: 0, L5: 0, L6: 3 };
  const m = traceCounts([...features, { id: 'f4', counts: {} }], sizes);
  assert.deepEqual(m.columns, ['L0', 'L1', 'L3']);
  assert.deepEqual(m.rows[0], { id: 'f1', counts: { L0: 1, L1: 1, L3: 1 }, empty: false });
  assert.deepEqual(m.rows[2].counts, { L0: 1, L1: 1, L3: 0 });
  assert.equal(m.rows[3].empty, true);
  const traced = traceCounts([{ id: 'f5', counts: { L6: 1, L2: 4 } }], sizes);
  assert.deepEqual(traced.columns, ['L0', 'L1', 'L2', 'L3', 'L6'], 'a counted layer shows even when its size is 0');
  assert.deepEqual(traced.rows[0].counts, { L0: 0, L1: 0, L2: 4, L3: 0, L6: 1 });
});

test('a card takes the first CARD_ROWS entries of a list, whatever the answer holds', () => {
  assert.equal(CARD_ROWS, 10);
  assert.deepEqual(capped(Array.from({ length: 30 }, (_, i) => i)), [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
  assert.deepEqual(capped([1, 2]), [1, 2]);
  assert.deepEqual(capped(undefined), []);
});

test('"needs attention" puts errors first, then warnings, then the rest, keeps their order within, and draws ten', () => {
  const item = (key, tone) => ({ key, tone });
  const items = [item('a', 'warn'), item('b', 'info'), item('c', 'err'), item('d', 'warn'), item('e', 'err'), item('f', 'info'),
    item('g', 'warn'), item('h', 'warn'), item('i', 'warn'), item('j', 'info'), item('k', 'warn'), item('l', 'err')];
  const { lines, rest } = attentionLines(items);
  assert.deepEqual(lines.map((i) => i.key), ['c', 'e', 'l', 'a', 'd', 'g', 'h', 'i', 'k', 'b']);
  assert.deepEqual(rest.map((i) => i.key), ['f', 'j'], 'the two past ten are named in words');
  assert.deepEqual(attentionLines(items.slice(0, 3)), { lines: [items[2], items[0], items[1]], rest: [] });
});

test('the gaps of a feature are said in words: the layers it rests on nothing of, no confirmed code, no tests', () => {
  assert.deepEqual(gapWords(['L2', 'code', 'tests'], { L2: 'PRD' }), [S.ov.gap.layer('PRD L2'), S.ov.gap.code, S.ov.gap.tests]);
  assert.deepEqual(gapWords(['L4'], {}), [S.ov.gap.layer('L4')]);
  assert.deepEqual(gapWords([], {}), []);
});

test('ladder splits each layer\'s links by target, earlier before later, on one shared scale', () => {
  const layers = [
    { layer: 'L0', count: 2, incoming: 4 }, { layer: 'L1', count: 5, incoming: 1 }, { layer: 'L3', count: 1, incoming: 0 },
    { layer: 'other', count: 1, incoming: 0 },
  ];
  const flows = [
    { from: 'L0', to: 'L1', confirmed: 1 }, { from: 'L1', to: 'L0', confirmed: 3 },
    { from: 'L3', to: 'L1', confirmed: 2 }, { from: 'L3', to: 'L0', confirmed: 1 },
  ];
  const { rows, maxCount, maxLinks, cross } = ladderRows(layers, flows);
  assert.deepEqual(rows.map((r) => r.layer), ['L0', 'L1', 'L3'], 'other has no row');
  assert.deepEqual(rows[0], { layer: 'L0', count: 2, incoming: 4, back: [], forward: [{ to: 'L1', n: 1 }], backTotal: 0, forwardTotal: 1 });
  assert.deepEqual(rows[2].back, [{ to: 'L0', n: 1 }, { to: 'L1', n: 2 }]);
  assert.equal(maxCount, 5);
  assert.equal(maxLinks, 3);
  assert.equal(cross, 7);
  assert.deepEqual(ladderRows([], []), { rows: [], maxCount: 1, maxLinks: 1, cross: 0 });
});

test('Esc closes the drawer from inside the overview and from the page body, and nowhere else', () => {
  const open = { selected: 'n_1', viewHidden: false, inView: false, onBody: true };
  assert.equal(closesDrawer({ key: 'Escape' }, open), true, 'focus fell to body after a click on plain text');
  assert.equal(closesDrawer({ key: 'Escape' }, { ...open, inView: true, onBody: false }), true);
  assert.equal(closesDrawer({ key: 'Escape' }, { ...open, onBody: false }), false, 'the top-bar search keeps its own Esc');
  assert.equal(closesDrawer({ key: 'Escape' }, { ...open, viewHidden: true }), false, 'another tab is showing');
  assert.equal(closesDrawer({ key: 'Escape' }, { ...open, selected: null }), false);
  assert.equal(closesDrawer({ key: 'Escape', defaultPrevented: true }, open), false);
  assert.equal(closesDrawer({ key: 'Enter' }, open), false);
});

test('a bar segment prints the longest label that fits, or nothing', () => {
  const measure = (text) => text.length * 6; // 6 px a character
  assert.equal(fitLabel(100, ['Batched 11', '11'], measure), 'Batched 11');
  assert.equal(fitLabel(60 + LABEL_GAP, ['Batched 11', '11'], measure), 'Batched 11', 'exactly enough room');
  assert.equal(fitLabel(40, ['Batched 11', '11'], measure), '11', 'the number alone');
  assert.equal(fitLabel(8, ['15', undefined], measure), '', 'an 8 px segment prints nothing instead of running into its neighbour');
  assert.equal(fitLabel(2, ['Batched 11', '11'], measure), '');
});

test('a bound file prints as its name under a shortened folder', () => {
  assert.deepEqual(fileLabel('backend/src/main/java/com/example/shop/outbound/controller/OutboundOrderController.java'),
    { dir: '…/controller/', name: 'OutboundOrderController.java' });
  assert.deepEqual(fileLabel('src/app.py'), { dir: 'src/', name: 'app.py' });
  assert.deepEqual(fileLabel('README.md'), { dir: '', name: 'README.md' });
  assert.deepEqual(fileLabel('a/b/c/d.ts', 2), { dir: '…/b/c/', name: 'd.ts' });
});
