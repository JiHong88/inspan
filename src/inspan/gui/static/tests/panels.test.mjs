import assert from 'node:assert/strict';
import test from 'node:test';

import { CENTER_MIN, COLLAPSE_SLACK, PANELS, dragWidth, restore } from '../panels.mjs';

test('dragged widths stay in range and leave the canvas usable', () => {
  assert.equal(dragWidth('left', 420, 1200), 420);
  assert.equal(dragWidth('left', 100, 1200), PANELS.left.min, 'just below the minimum snaps to it');
  assert.equal(dragWidth('left', 9000, 1200), PANELS.left.max);
  assert.equal(dragWidth('right', 700, 900), 900 - CENTER_MIN, 'the canvas keeps its minimum width');
  assert.equal(dragWidth('left', PANELS.left.min - COLLAPSE_SLACK - 1, 1200), null, 'far below the minimum hides the panel');
});

test('saved panel state is restored defensively', () => {
  assert.deepEqual(restore(null), { left: { width: 300, hidden: false }, right: { width: 360, hidden: false } });
  assert.deepEqual(restore('{"left":{"width":9999,"hidden":true},"right":{"width":"x"}}'),
    { left: { width: PANELS.left.max, hidden: true }, right: { width: 360, hidden: false } });
  assert.deepEqual(restore('not json').left, { width: 300, hidden: false });
});

test('a one-sided drawer width stays in its range and leaves room for the rest', async () => {
  const { clampWidth, CENTER_MIN } = await import('../panels.mjs');
  const range = { min: 280, max: 720, initial: 380 };
  assert.equal(clampWidth(range, 100, 1400), 280);
  assert.equal(clampWidth(range, 900, 1400), 720);
  assert.equal(clampWidth(range, 500, 1400), 500);
  assert.equal(clampWidth(range, 700, 600 + CENTER_MIN), 600);
  assert.equal(clampWidth(range, 700, 100), 280);
});

test('each screen passes its own ranges: drags, restores and one-sided screens use them', () => {
  const ranges = { left: { min: 180, max: 560, initial: 280 }, right: { min: 300, max: 760, initial: 400 } };
  assert.equal(dragWidth('right', 740, 2000, ranges), 740, 'past the default maximum, within this screen\'s');
  assert.equal(dragWidth('right', 250, 2000, ranges), 300);
  assert.equal(dragWidth('right', 300 - COLLAPSE_SLACK - 1, 2000, ranges), null);
  assert.deepEqual(restore(null, ranges), { left: { width: 280, hidden: false }, right: { width: 400, hidden: false } });
  assert.deepEqual(restore('{"left":{"width":300},"right":{"width":1000,"hidden":true}}', ranges),
    { left: { width: 300, hidden: false }, right: { width: 760, hidden: true } }, 'an older key read with this screen\'s ranges');
  const right = { right: { min: 280, max: 640, initial: 360 } };
  assert.deepEqual(restore('{"left":{"width":300},"right":{"width":500}}', right), { right: { width: 500, hidden: false } },
    'only the sides the screen has');
});

test('a range can start hidden; an older key gives widths only so a new default wins once', () => {
  const ranges = { left: { min: 180, max: 560, initial: 280, hidden: true }, right: { min: 300, max: 760, initial: 400 } };
  assert.deepEqual(restore(null, ranges), { left: { width: 280, hidden: true }, right: { width: 400, hidden: false } });
  const old = '{"left":{"width":333,"hidden":false},"right":{"width":500,"hidden":true}}';
  assert.deepEqual(restore(old, ranges, { widthsOnly: true }), { left: { width: 333, hidden: true }, right: { width: 500, hidden: false } });
  assert.deepEqual(restore(old, ranges), { left: { width: 333, hidden: false }, right: { width: 500, hidden: true } },
    'the viewer\'s own later choice is kept');
});

test('panels read their own key, fall back to older ones (widths only), and write only their own', async () => {
  const store = new Map([['test:old-b', '{"left":{"width":222},"right":{"width":444,"hidden":true}}'],
    ['test:old-a', '{"left":{"width":250,"hidden":false},"right":{"width":444,"hidden":true}}']]);
  const listeners = [];
  globalThis.window = { localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, v) } };
  globalThis.document = { addEventListener: (type, fn) => listeners.push([type, fn]), body: { classList: { add() {}, remove() {} } } };
  const el = () => ({ attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {}, title: '' });
  const main = { hidden: false, style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
    classList: { set: new Set(), toggle(c, on) { if (on) this.set.add(c); else this.set.delete(c); } },
    getBoundingClientRect: () => ({ width: 1400, left: 0, right: 1400 }) };
  const toggles = { left: el(), right: el() };
  const labels = { show: { left: 'show L', right: 'show R' }, hide: { left: 'hide L', right: 'hide R' } };
  try {
    const { Panels } = await import('../panels.mjs');
    const ranges = { left: { min: 180, max: 560, initial: 280, hidden: true }, right: { min: 300, max: 760, initial: 400 } };
    const panels = new Panels({ main, splitters: { left: el(), right: el() }, toggles, labels, ranges,
      store: 'test:new', fallbackStore: ['test:old-a', 'test:old-b'] });
    assert.equal(main.style.props['--left-w'], '0px', 'the new default (list hidden) wins over the older key');
    assert.ok(main.classList.set.has('left-hidden'));
    assert.equal(main.style.props['--right-w'], '444px', 'the newest older key gives its width, not its hidden flag');
    assert.equal(toggles.left.title, 'show L');
    assert.equal(store.has('test:new'), false, 'nothing is written until the viewer acts');
    panels.toggle('right');
    assert.equal(main.style.props['--right-w'], '0px');
    assert.deepEqual(JSON.parse(store.get('test:new')), { left: { width: 250, hidden: true }, right: { width: 444, hidden: true } },
      'what is saved is the state as it is');
    assert.equal(JSON.parse(store.get('test:old-a')).left.hidden, false, 'the older key is left alone');
    const again = new Panels({ main, splitters: { left: el(), right: el() }, toggles: { left: el(), right: el() }, labels, ranges,
      store: 'test:new', fallbackStore: ['test:old-a'] });
    assert.equal(again.state.right.hidden, true, 'the viewer\'s own key wins from then on');
    const [, keydown] = listeners.filter(([type]) => type === 'keydown').at(-1);
    let prevented = false;
    keydown({ metaKey: true, key: 'b', shiftKey: false, altKey: false, preventDefault: () => { prevented = true; } });
    assert.ok(prevented && !main.classList.set.has('left-hidden'), 'Cmd+B shows the left side while the screen is shown');
    assert.equal(JSON.parse(store.get('test:new')).left.hidden, false, 'the viewer\'s own choice is saved');
    // The B key under a layout that gives no Latin letter (Hangul mode sends ㅠ for it): the same shortcut.
    const hangul = { ctrlKey: true, key: 'ㅠ', code: 'KeyB', shiftKey: false, altKey: false, preventDefault() {} };
    keydown(hangul);
    assert.ok(main.classList.set.has('left-hidden'), 'Ctrl+B in Hangul mode hides it');
    keydown({ ...hangul, key: 'ㅍ', code: 'KeyV' });
    keydown({ ...hangul, key: 'x', code: 'KeyB' }); // a layout that gives another Latin letter on that key keeps its own letters
    assert.ok(main.classList.set.has('left-hidden'), 'another key, or another Latin letter on the B key, is not the shortcut');
    keydown({ ...hangul, key: 'B', code: 'KeyN' });
    assert.ok(!main.classList.set.has('left-hidden'), 'the letter B wherever the layout puts it (Caps Lock gives it in upper case)');
    main.hidden = true;
    keydown({ ctrlKey: true, key: 'b', shiftKey: false, altKey: false, preventDefault: () => assert.fail('hidden screen') });
    // A screen with a side on its right only (the Connections tab, the Business steps tab): a state saved
    // when it had a left side too is read for the right side alone, Ctrl+B is left to the browser, and
    // Ctrl+Alt+B hides and shows that side.
    store.set('test:one', '{"left":{"width":280,"hidden":false},"right":{"width":500,"hidden":false}}');
    const oneMain = { ...main, hidden: false, style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
      classList: { set: new Set(), toggle(c, on) { if (on) this.set.add(c); else this.set.delete(c); } } };
    const one = new Panels({ main: oneMain, splitters: { right: el() }, toggles: { right: el() }, labels, ranges: { right: { min: 300, max: 760, initial: 480 } }, store: 'test:one' });
    assert.deepEqual([one.state, oneMain.style.props], [{ right: { width: 500, hidden: false } }, { '--right-w': '500px' }]);
    const [, oneKey] = listeners.filter(([type]) => type === 'keydown').at(-1);
    oneKey({ ctrlKey: true, key: 'b', shiftKey: false, altKey: false, preventDefault: () => assert.fail('no left side: the key is not taken') });
    assert.deepEqual([...oneMain.classList.set], []);
    oneKey({ ctrlKey: true, key: 'b', shiftKey: false, altKey: true, preventDefault() {} });
    assert.deepEqual([[...oneMain.classList.set], JSON.parse(store.get('test:one'))], [['right-hidden'], { right: { width: 500, hidden: true } }]);
  } finally {
    delete globalThis.window;
    delete globalThis.document;
  }
});

// --- the window fit (finding panels-squeeze-map-to-zero) -------------------------------------
const FLOW = { left: { min: 180, max: 560, initial: 280, hidden: true }, right: { min: 300, max: 760, initial: 480 } };
const shown = (left, right) => ({ left: { width: left, hidden: false }, right: { width: right, hidden: false } });
const centre = (fitted, total, gutter = 5) => total - fitted.left - fitted.right - gutter * Object.values(fitted).filter(Boolean).length;

test('chosen widths are fitted to the window: the centre keeps its minimum and nothing overflows', async () => {
  const { fitWidths, GUTTER } = await import('../panels.mjs');
  assert.equal(GUTTER, 5);
  assert.deepEqual(fitWidths(shown(560, 760), 1920, FLOW), { left: 560, right: 760 }, 'room for both: as chosen');
  // The finding: 560 + 760 at 1440 left the map 110 px, at 1280 and 1024 nothing and a page wider than the window.
  for (const total of [1440, 1280, 1024]) {
    const fitted = fitWidths(shown(560, 760), total, FLOW);
    assert.ok(centre(fitted, total) >= CENTER_MIN, `${total}: centre ${centre(fitted, total)}`);
    assert.ok(centre(fitted, total) < CENTER_MIN + 2, `${total}: no more is taken than needed`);
    assert.ok(fitted.left >= FLOW.left.min && fitted.right >= FLOW.right.min, `${total}: both sides keep their minimum`);
    assert.ok(fitted.left < 560 && fitted.right < 760, `${total}: both sides give way`);
  }
  // The saved state of the second route: {left 280, right 760} at 1024 gave a 0 px centre.
  const saved = fitWidths(shown(280, 760), 1024, FLOW);
  assert.ok(centre(saved, 1024) >= CENTER_MIN && saved.left + saved.right + 10 + CENTER_MIN <= 1024);
  // Default widths with the list opened at 1024 gave 254.
  assert.ok(centre(fitWidths(shown(280, 480), 1024, FLOW), 1024) >= CENTER_MIN);
  // Sides give back what they hold above their minimum, in proportion.
  assert.deepEqual(fitWidths(shown(280, 400), 280 + 400 + 10 + CENTER_MIN - 100, FLOW), { left: 230, right: 350 });
  assert.deepEqual(fitWidths(shown(180, 500), 180 + 500 + 10 + CENTER_MIN - 100, FLOW), { left: 180, right: 400 }, 'a side at its minimum stays');
});

test('the fit leaves the choice alone, ignores hidden sides and unlaid screens, and never exceeds a tiny screen', async () => {
  const { fitWidths } = await import('../panels.mjs');
  const state = shown(560, 760);
  fitWidths(state, 1024, FLOW);
  assert.deepEqual(state, shown(560, 760), 'the chosen widths are not changed');
  const leftHidden = { left: { width: 560, hidden: true }, right: { width: 760, hidden: false } };
  assert.deepEqual(fitWidths(leftHidden, 1280, FLOW), { left: 0, right: 760 }, 'a hidden side takes nothing and no separator');
  assert.deepEqual(fitWidths(leftHidden, 1024, FLOW), { left: 0, right: 1024 - 5 - CENTER_MIN });
  assert.deepEqual(fitWidths(state, 0, FLOW), { left: 560, right: 760 }, 'a hidden screen has no width yet');
  assert.deepEqual(fitWidths(state, NaN, FLOW), { left: 560, right: 760 });
  assert.deepEqual(fitWidths({ left: { width: 9999, hidden: false }, right: { width: 1, hidden: false } }, 4000, FLOW), { left: 560, right: 300 },
    'each side stays in its own range');
  // Narrower than both minimums and the centre: the sides are squeezed, the centre keeps its width.
  const tiny = fitWidths(state, 700, FLOW);
  assert.ok(tiny.left + tiny.right + 10 + CENTER_MIN <= 700 && tiny.left > 0 && tiny.right > 0);
  assert.deepEqual(fitWidths(state, 200, FLOW), { left: 0, right: 0 }, 'no room beside the centre at all');
  assert.deepEqual(fitWidths({ right: { width: 760, hidden: false } }, 1024, { right: { min: 300, max: 760, initial: 380 } }, { gutter: 32 }),
    { right: 1024 - 32 - CENTER_MIN }, 'a one-sided screen with its own gutter');
});

// A page double for Panels and Resizer: a resizable `main`, focusable controls, ResizeObserver.
function fakePage(width, stored = {}) {
  const store = new Map(Object.entries(stored));
  const page = { store, width, observers: [], keydown: [], active: null };
  const el = (id) => ({ id, attrs: {}, listeners: {}, title: '', setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k] ?? null; },
    addEventListener(type, fn) { this.listeners[type] = fn; }, removeEventListener() {}, setPointerCapture() {}, releasePointerCapture() {},
    classList: { add() {}, remove() {} }, focus() { page.active = this; }, contains(other) { return other === this || (other && other.parent === this); } });
  page.el = el;
  page.main = { hidden: false, style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
    classList: { set: new Set(), toggle(c, on) { if (on) this.set.add(c); else this.set.delete(c); } },
    getBoundingClientRect: () => ({ width: page.width, left: 0, right: page.width }) };
  page.byId = {};
  globalThis.window = { localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, v) } };
  globalThis.document = { addEventListener: (type, fn) => { if (type === 'keydown') page.keydown.push(fn); },
    body: { classList: { add() {}, remove() {} } }, getElementById: (id) => page.byId[id] || null,
    get activeElement() { return page.active; } };
  globalThis.ResizeObserver = class { constructor(fn) { this.fn = fn; } observe() { page.observers.push(this.fn); } };
  page.resize = (to) => { page.width = to; for (const fn of page.observers) fn(); };
  page.close = () => { delete globalThis.window; delete globalThis.document; delete globalThis.ResizeObserver; };
  return page;
}

function flowPanels(page, Panels, extra = {}) {
  const splitters = { left: page.el('split-left'), right: page.el('split-right') };
  splitters.left.attrs['aria-controls'] = 'panel-left';
  splitters.right.attrs['aria-controls'] = 'panel-right';
  const toggles = { left: page.el('toggle-left'), right: page.el('toggle-right') };
  page.byId['panel-left'] = page.el('panel-left');
  page.byId['panel-right'] = page.el('panel-right');
  const changes = [];
  const panels = new Panels({ main: page.main, splitters, toggles, ranges: FLOW, store: 'test:flow',
    labels: { show: { left: 'show L', right: 'show R' }, hide: { left: 'hide L', right: 'hide R' } },
    onChange: (change) => changes.push(change), ...extra });
  return { panels, splitters, toggles, changes };
}

const px = (page, side) => Number.parseInt(page.main.style.props[`--${side}-w`], 10);

test('a restored state is fitted to the window on load and again on every resize; the saved choice stays', async () => {
  const saved = '{"left":{"width":280,"hidden":false},"right":{"width":760,"hidden":false}}';
  const page = fakePage(1024, { 'test:flow': saved });
  try {
    const { Panels } = await import('../panels.mjs');
    const { panels, splitters, changes } = flowPanels(page, Panels);
    assert.ok(1024 - px(page, 'left') - px(page, 'right') - 10 >= CENTER_MIN, 'restored widths are clamped, not applied blindly');
    assert.ok(px(page, 'right') < 760 && px(page, 'left') >= FLOW.left.min);
    assert.equal(splitters.right.attrs['aria-valuenow'], String(px(page, 'right')), 'the separator reports the width on screen');
    assert.deepEqual(panels.state, shown(280, 760), 'the choice itself is kept');
    assert.equal(page.store.get('test:flow'), saved, 'fitting writes nothing');
    const before = changes.length;
    page.resize(1920);
    assert.deepEqual([px(page, 'left'), px(page, 'right')], [280, 760], 'a wider window gives the chosen widths back');
    assert.equal(changes.length, before + 1, 'the screen is told to lay out again');
    page.resize(1920);
    assert.equal(changes.length, before + 1, 'no change, no redraw');
    for (const width of [1440, 1280, 1024]) {
      page.resize(width);
      assert.ok(width - px(page, 'left') - px(page, 'right') - 10 >= CENTER_MIN, `resize to ${width}`);
      assert.ok(px(page, 'left') + px(page, 'right') + 10 <= width, `no overflow at ${width}`);
    }
    assert.equal(page.store.get('test:flow'), saved);
    page.resize(0); // the screen is hidden (another tab): nothing to fit to
    assert.deepEqual([px(page, 'left'), px(page, 'right')], [280, 760]);
    page.resize(1100); // shown again in a narrower window
    assert.ok(1100 - px(page, 'left') - px(page, 'right') - 10 >= CENTER_MIN);
  } finally {
    page.close();
  }
});

test('showing a side in a narrow window squeezes both; a manual resize starts from the widths on screen', async () => {
  const page = fakePage(1280, { 'test:flow': '{"left":{"width":560,"hidden":true},"right":{"width":760,"hidden":false}}' });
  try {
    const { Panels } = await import('../panels.mjs');
    const { panels, splitters } = flowPanels(page, Panels);
    assert.deepEqual([px(page, 'left'), px(page, 'right')], [0, 760], 'one side fits');
    page.keydown.at(-1)({ ctrlKey: true, key: 'b', shiftKey: false, altKey: false, preventDefault() {} });
    const [left, right] = [px(page, 'left'), px(page, 'right')];
    assert.ok(left < 560 && right < 760 && 1280 - left - right - 10 >= CENTER_MIN, `Ctrl+B: ${left} + ${right}`);
    assert.deepEqual(JSON.parse(page.store.get('test:flow')), shown(560, 760), 'the toggle saves the choice, not the squeezed widths');
    // ArrowLeft on the right separator grows the right side: the centre is at its minimum, so the
    // side takes at most the rounding pixel, and the left side does not spring back to 560.
    splitters.right.listeners.keydown({ key: 'ArrowLeft', shiftKey: false, preventDefault() {} });
    assert.equal(px(page, 'left'), left);
    assert.equal(1280 - left - px(page, 'right') - 10, CENTER_MIN);
    assert.deepEqual(panels.state, shown(left, px(page, 'right')), 'the widths on screen became the choice');
    const grown = px(page, 'right');
    splitters.right.listeners.keydown({ key: 'ArrowRight', shiftKey: true, preventDefault() {} });
    assert.deepEqual([px(page, 'left'), px(page, 'right')], [left, grown - 64], 'shrinking one side leaves the other');
    // A drag of the left separator cannot push the centre under its minimum either.
    splitters.left.listeners.pointerdown({ button: 0, pointerId: 1, preventDefault() {} });
    splitters.left.listeners.pointermove({ clientX: 900 });
    assert.equal(1280 - px(page, 'left') - px(page, 'right') - 10, CENTER_MIN, 'the drag stops where the centre is at its minimum');
    assert.equal(px(page, 'right'), grown - 64);
    splitters.left.listeners.pointerup({});
    assert.equal(JSON.parse(page.store.get('test:flow')).left.width, px(page, 'left'), 'the drag saves what it left on screen');
  } finally {
    page.close();
  }
});

test('hiding a side keeps keyboard focus: from its separator or from inside it to its toggle', async () => {
  const page = fakePage(1600);
  try {
    const { Panels } = await import('../panels.mjs');
    const { panels, splitters, toggles } = flowPanels(page, Panels);
    page.active = splitters.right;
    splitters.right.listeners.keydown({ key: 'Enter', preventDefault() {} });
    assert.ok(panels.state.right.hidden);
    assert.equal(page.active, toggles.right, 'Enter on the separator: focus moves to the button that shows the panel again');
    panels.toggle('left', false);
    page.active = { parent: page.byId['panel-left'] }; // a control inside the list
    page.keydown.at(-1)({ ctrlKey: true, key: 'b', shiftKey: false, altKey: false, preventDefault() {} });
    assert.equal(page.active, toggles.left, 'Ctrl+B from inside the list');
    panels.toggle('left', false);
    const elsewhere = page.el('search');
    page.active = elsewhere;
    panels.toggle('left');
    assert.equal(page.active, elsewhere, 'focus elsewhere is left alone');
    panels.toggle('right', false);
    assert.equal(page.active, elsewhere, 'showing a side does not move focus');
  } finally {
    page.close();
  }
});

test('the overview drawer is fitted to the window too and keeps its chosen width', async () => {
  const page = fakePage(1024, { 'test:drawer': '720' });
  try {
    const { Resizer } = await import('../panels.mjs');
    const splitter = page.el('split-ov');
    const resizer = new Resizer({ main: page.main, splitter, variable: '--ov-w', store: 'test:drawer', range: { min: 280, max: 720, initial: 380 } });
    assert.equal(page.main.style.props['--ov-w'], `${1024 - CENTER_MIN}px`, 'the saved 720 would leave the page 304 px');
    assert.equal(splitter.attrs['aria-valuenow'], String(1024 - CENTER_MIN));
    page.resize(1920);
    assert.equal(page.main.style.props['--ov-w'], '720px');
    page.resize(900);
    assert.equal(page.main.style.props['--ov-w'], `${900 - CENTER_MIN}px`);
    assert.equal(page.store.get('test:drawer'), '720', 'fitting writes nothing');
    splitter.listeners.keydown({ key: 'ArrowRight', shiftKey: false, preventDefault() {} });
    assert.equal(page.main.style.props['--ov-w'], `${900 - CENTER_MIN - 16}px`, 'an arrow key steps from the width on screen');
    assert.equal(resizer.width, 900 - CENTER_MIN - 16);
    assert.equal(page.store.get('test:drawer'), String(900 - CENTER_MIN - 16));
  } finally {
    page.close();
  }
});
