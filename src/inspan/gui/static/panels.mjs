// Side panels like an editor's sidebars: drag the separators to resize, double-click to reset,
// drag far past the minimum or press the toggle buttons / Ctrl(Cmd)+B (left), Ctrl(Cmd)+Alt+B
// (right) to hide and show. Each screen passes its own ranges and storage key; sizes are a
// per-viewer convenience kept in localStorage when available. The chosen widths are a wish: what
// is drawn is fitted to the window (fitWidths) on load, on every resize and after a restore, so
// the centre keeps CENTER_MIN and the page never grows wider than the window.
import { keyLetter } from './dom.mjs';

export const PANELS = {
  left: { min: 180, max: 560, initial: 300 },
  right: { min: 280, max: 720, initial: 360 },
};
export const CENTER_MIN = 320; // app.css keeps the same floor on the centre column (--center-min)
export const GUTTER = 5; // one separator column per shown side (app.css .main.panes)
export const COLLAPSE_SLACK = 80; // dragging this far below the minimum hides the panel

// Width for a dragged separator: clamped to the panel range and to what leaves the centre usable.
// Returns null when the drag should collapse the panel.
export function dragWidth(side, requested, available, ranges = PANELS, centerMin = CENTER_MIN) {
  const { min, max } = ranges[side];
  if (requested < min - COLLAPSE_SLACK) return null;
  const room = Math.max(min, available - centerMin);
  return Math.round(Math.min(Math.max(requested, min), max, room));
}

// The widths to draw in a screen `total` px wide: each shown side's chosen width (kept in its
// range), shrunk while the sides, their separators and a centre of `centerMin` do not fit.
// Sides first give back what they hold above their minimum, in proportion; a screen too narrow
// even for the minimums squeezes them further, so the sum never exceeds what the screen has
// beside the centre. Hidden sides are 0. `state` is not changed: a wider window gives the chosen
// widths back. A screen that is not laid out (hidden, `total` 0) keeps the chosen widths.
export function fitWidths(state, total, ranges = PANELS, { centerMin = CENTER_MIN, gutter = GUTTER } = {}) {
  const fitted = {};
  const shown = [];
  for (const side of Object.keys(ranges)) {
    const item = state[side];
    if (!item || item.hidden) {
      fitted[side] = 0;
      continue;
    }
    fitted[side] = Math.round(Math.min(Math.max(item.width, ranges[side].min), ranges[side].max));
    shown.push(side);
  }
  if (!shown.length || !Number.isFinite(total) || total <= 0) return fitted;
  const sum = (pick) => shown.reduce((n, side) => n + pick(side), 0);
  const room = Math.max(0, Math.floor(total) - gutter * shown.length - centerMin);
  const over = sum((side) => fitted[side]) - room;
  if (over <= 0) return fitted;
  const slack = sum((side) => fitted[side] - ranges[side].min);
  if (slack >= over) {
    for (const side of shown) fitted[side] = Math.floor(fitted[side] - ((fitted[side] - ranges[side].min) * over) / slack);
    return fitted;
  }
  const minimums = sum((side) => ranges[side].min);
  for (const side of shown) fitted[side] = Math.floor((ranges[side].min * room) / minimums);
  return fitted;
}

// Saved state for the sides `ranges` names, each clamped to its range; anything unreadable falls
// back to the initial widths and each range's default `hidden` (shown unless it says true).
// `widthsOnly` keeps the defaults' hidden flags (an older key whose shown/hidden no longer applies).
export function restore(raw, ranges = PANELS, { widthsOnly = false } = {}) {
  const state = Object.fromEntries(Object.entries(ranges).map(([side, r]) => [side, { width: r.initial, hidden: r.hidden === true }]));
  try {
    const saved = JSON.parse(raw || 'null');
    for (const side of Object.keys(ranges)) {
      const item = saved && saved[side];
      if (!item) continue;
      if (Number.isFinite(item.width)) state[side].width = Math.min(Math.max(item.width, ranges[side].min), ranges[side].max);
      if (!widthsOnly) state[side].hidden = item.hidden === true;
    }
  } catch {
    // ignore unreadable preferences
  }
  return state;
}

function read(key) {
  try {
    return key ? window.localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function write(key, state) {
  try {
    window.localStorage.setItem(key, JSON.stringify(state));
  } catch {
    // private windows or blocked storage: sizes reset on reload
  }
}

// Width for a one-sided drawer: clamped to its range and to what leaves the rest usable.
export function clampWidth(range, requested, available) {
  const room = Math.max(range.min, available - CENTER_MIN);
  return Math.round(Math.min(Math.max(requested, range.min), range.max, room));
}

// Calls `changed` when the box of `main` changes width: a window resize, or a screen shown again
// after it was hidden. Nothing happens where there is no layout (unit tests).
function watchWidth(main, changed) {
  if (typeof ResizeObserver === 'function') new ResizeObserver(changed).observe(main);
  else if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') window.addEventListener('resize', changed);
}

// One resizable drawer on the right of a flex row (the overview's detail drawer): drag the
// separator, double-click to reset, arrow keys to step. The width is a per-viewer preference.
export class Resizer {
  constructor({ main, splitter, variable, range, store, onChange }) {
    this.main = main;
    this.splitter = splitter;
    this.variable = variable;
    this.range = range;
    this.store = store;
    this.onChange = onChange || (() => {});
    this.width = this.read(); // the chosen width; `fitted` is what the window lets it be
    this.bind();
    this.apply();
    watchWidth(this.main, () => { if (this.fit() !== this.fitted) this.apply(); });
  }

  fit() {
    const total = this.main.getBoundingClientRect().width;
    return total > 0 ? clampWidth(this.range, this.width, total) : this.width;
  }

  read() {
    try {
      const saved = Number(window.localStorage.getItem(this.store));
      if (Number.isFinite(saved) && saved >= this.range.min && saved <= this.range.max) return saved;
    } catch {
      // unreadable preferences
    }
    return this.range.initial;
  }

  apply({ save = false } = {}) {
    this.fitted = this.fit();
    this.main.style.setProperty(this.variable, `${this.fitted}px`);
    this.splitter.setAttribute('aria-valuenow', String(this.fitted));
    this.splitter.setAttribute('aria-valuemin', String(this.range.min));
    this.splitter.setAttribute('aria-valuemax', String(this.range.max));
    if (save) {
      try {
        window.localStorage.setItem(this.store, String(this.width));
      } catch {
        // private windows or blocked storage: the width resets on reload
      }
    }
    this.onChange();
  }

  set(requested) {
    this.width = clampWidth(this.range, requested, this.main.getBoundingClientRect().width);
  }

  bind() {
    const splitter = this.splitter;
    splitter.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      splitter.setPointerCapture(event.pointerId);
      splitter.classList.add('dragging');
      document.body.classList.add('resizing');
      const box = this.main.getBoundingClientRect();
      const move = (e) => { this.set(box.right - e.clientX); this.apply(); };
      const up = () => {
        splitter.releasePointerCapture(event.pointerId);
        splitter.classList.remove('dragging');
        document.body.classList.remove('resizing');
        splitter.removeEventListener('pointermove', move);
        splitter.removeEventListener('pointerup', up);
        splitter.removeEventListener('pointercancel', up);
        this.apply({ save: true });
      };
      splitter.addEventListener('pointermove', move);
      splitter.addEventListener('pointerup', up);
      splitter.addEventListener('pointercancel', up);
    });
    splitter.addEventListener('dblclick', () => { this.width = this.range.initial; this.apply({ save: true }); });
    splitter.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const step = event.shiftKey ? 64 : 16;
      this.set(this.fitted + (event.key === 'ArrowLeft' ? step : -step)); // from the width on screen
      this.apply({ save: true });
    });
  }
}

// Resizable side panels of one grid screen. `main` gets --left-w / --right-w and the classes
// left-hidden / right-hidden; `ranges` names the sides it has ({left, right} or just one).
// `store` is this screen's localStorage key; `fallbackStore` (an older key, or a list of them,
// newest first) is read once when `store` is empty: only its widths carry over, so a changed
// default (a range's `hidden`) wins once. Toggles are optional. The shortcuts act only while
// `main` is shown. `state` holds the widths the viewer chose (what is saved); `fitted` holds the
// widths drawn, which fitWidths keeps inside the window. `gutter` is the width one shown side
// adds besides itself (its separator), `centerMin` what the middle keeps.
export class Panels {
  constructor({ main, splitters, toggles = {}, labels, ranges = PANELS, store, fallbackStore = null, onChange,
    gutter = GUTTER, centerMin = CENTER_MIN }) {
    this.main = main;
    this.splitters = splitters; // {left?, right?}
    this.toggles = toggles; // {left?, right?}
    this.ranges = ranges;
    this.sides = Object.keys(ranges);
    this.store = store;
    this.onChange = onChange || (() => {});
    this.labels = labels;
    this.fitOptions = { gutter, centerMin };
    this.fitted = {};
    const own = read(store);
    const older = own === null ? [].concat(fallbackStore || []).map(read).find((raw) => raw !== null) : null;
    this.state = own !== null ? restore(own, ranges) : restore(older, ranges, { widthsOnly: true });
    for (const side of this.sides) {
      if (this.splitters[side]) this.bindSplitter(side);
      if (this.toggles[side]) this.toggles[side].addEventListener('click', () => this.toggle(side));
    }
    document.addEventListener('keydown', (event) => {
      if (!(event.metaKey || event.ctrlKey) || keyLetter(event) !== 'b' || event.shiftKey) return; // the B key under any layout (Hangul mode sends ㅠ)
      if (this.main.hidden) return;
      const side = event.altKey ? 'right' : 'left';
      if (!this.ranges[side]) return;
      event.preventDefault();
      this.toggle(side);
    });
    this.apply();
    watchWidth(this.main, () => this.refit());
  }

  total() {
    return this.main.getBoundingClientRect().width;
  }

  // The window or the screen changed width: fit the chosen widths again. Nothing is saved, so
  // the choice comes back when there is room for it.
  refit() {
    if (this.dragging) return; // the drag clamps to the window itself
    const fitted = fitWidths(this.state, this.total(), this.ranges, this.fitOptions);
    if (this.sides.some((side) => fitted[side] !== this.fitted[side])) this.apply();
  }

  // Before a manual resize the widths on screen become the chosen ones: the side being resized
  // starts where it is drawn and the other side does not spring back to an older, wider choice.
  adopt() {
    for (const side of this.sides) {
      if (!this.state[side].hidden && this.fitted[side] > 0) this.state[side].width = this.fitted[side];
    }
  }

  apply({ save = false, dragging = false } = {}) {
    this.fitted = fitWidths(this.state, this.total(), this.ranges, this.fitOptions);
    for (const side of this.sides) {
      const { hidden } = this.state[side];
      const width = this.fitted[side];
      this.main.style.setProperty(`--${side}-w`, hidden ? '0px' : `${width}px`);
      this.main.classList.toggle(`${side}-hidden`, hidden);
      const toggle = this.toggles[side];
      if (toggle) {
        toggle.setAttribute('aria-pressed', String(!hidden));
        toggle.title = hidden ? this.labels.show[side] : this.labels.hide[side];
        toggle.setAttribute('aria-label', toggle.title);
      }
      const splitter = this.splitters[side];
      if (splitter) {
        splitter.setAttribute('aria-valuenow', String(hidden ? 0 : width));
        splitter.setAttribute('aria-valuemin', String(this.ranges[side].min));
        splitter.setAttribute('aria-valuemax', String(this.ranges[side].max));
      }
    }
    if (save && this.store) write(this.store, this.state);
    this.onChange({ dragging });
  }

  toggle(side, hidden = !this.state[side].hidden) {
    const focused = hidden && this.holdsFocus(side);
    this.state[side].hidden = hidden;
    this.apply({ save: true });
    if (focused) this.focusToggle(side);
  }

  // Whether keyboard focus is on a side's separator or inside the panel it controls
  // (aria-controls): hiding that side would drop the focus on the page body.
  holdsFocus(side) {
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const splitter = this.splitters[side];
    if (!active || !splitter) return false;
    if (active === splitter) return true;
    const id = typeof splitter.getAttribute === 'function' ? splitter.getAttribute('aria-controls') : null;
    const panel = id && typeof document.getElementById === 'function' ? document.getElementById(id) : null;
    return Boolean(panel && panel.contains(active));
  }

  // Focus goes to the button that shows the side again, so the keyboard keeps its place.
  focusToggle(side) {
    const toggle = this.toggles[side];
    if (toggle && typeof toggle.focus === 'function') toggle.focus();
  }

  // What `side` and the centre can share: the screen without the other shown side (as drawn)
  // and without the separators.
  available(side) {
    const others = this.sides.filter((other) => other !== side && !this.state[other].hidden);
    const taken = others.reduce((n, other) => n + (this.fitted[other] ?? this.state[other].width), 0);
    return this.total() - taken - this.fitOptions.gutter * (others.length + 1);
  }

  bindSplitter(side) {
    const splitter = this.splitters[side];
    const range = this.ranges[side];
    splitter.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      splitter.setPointerCapture(event.pointerId);
      splitter.classList.add('dragging');
      document.body.classList.add('resizing');
      const box = this.main.getBoundingClientRect();
      const before = this.state[side].width; // reopening after a drag-to-hide restores this width
      const focused = this.holdsFocus(side);
      this.dragging = true;
      const move = (e) => {
        this.adopt();
        const requested = side === 'left' ? e.clientX - box.left : box.right - e.clientX;
        const width = dragWidth(side, requested, this.available(side), this.ranges, this.fitOptions.centerMin);
        if (width === null) {
          this.state[side] = { width: before, hidden: true };
        } else {
          this.state[side] = { width, hidden: false };
        }
        this.apply({ dragging: true });
      };
      const up = () => {
        splitter.releasePointerCapture(event.pointerId);
        splitter.classList.remove('dragging');
        document.body.classList.remove('resizing');
        splitter.removeEventListener('pointermove', move);
        splitter.removeEventListener('pointerup', up);
        splitter.removeEventListener('pointercancel', up);
        this.dragging = false;
        this.apply({ save: true });
        if (focused && this.state[side].hidden) this.focusToggle(side);
      };
      splitter.addEventListener('pointermove', move);
      splitter.addEventListener('pointerup', up);
      splitter.addEventListener('pointercancel', up);
    });
    splitter.addEventListener('dblclick', () => {
      this.state[side] = { width: range.initial, hidden: false };
      this.apply({ save: true });
    });
    splitter.addEventListener('keydown', (event) => {
      const step = event.shiftKey ? 64 : 16;
      const grow = side === 'left' ? 'ArrowRight' : 'ArrowLeft';
      const shrink = side === 'left' ? 'ArrowLeft' : 'ArrowRight';
      if (event.key === 'Enter') {
        event.preventDefault();
        this.toggle(side);
        return;
      }
      if (event.key !== grow && event.key !== shrink) return;
      event.preventDefault();
      this.adopt();
      const current = this.state[side].hidden ? 0 : this.state[side].width;
      const width = dragWidth(side, Math.max(current + (event.key === grow ? step : -step), range.min), this.available(side), this.ranges,
        this.fitOptions.centerMin);
      this.state[side] = { width, hidden: false };
      this.apply({ save: true });
    });
  }
}
