// Business steps: one lane per L1 workflow, domain_rule or archive_policy (GET /api/steps), in the
// order their depends_on Edges give. A lane is a row of step stations (a state machine draws its
// states with transition arcs); the L3 user flows that implement it fold out under it. Picking a
// lane or a step plays it: dots run along the arrows from that step on, then the
// links that rest on the flow and the lanes after it light up. The side panel shows what was picked:
// a lane or an L3 child (every Node resting on it by depth, its files), or one step (its text, the
// arrows in and out, what rests on that step) with a way back to the whole flow. It resizes and
// hides like the first tab's details (panels.mjs). The hash is #steps/<lane>[/<child>][/<step n>].
import { api } from './api.mjs';
import { clear, cliButton, errorBox, h, layerTextVar, layerVar, overflowSides } from './dom.mjs';
import { S } from './i18n.mjs';
import { Panels } from './panels.mjs';

// The side panel's width range; its grid track is 20px narrower (the screen's right padding), so
// the separator stays under the pointer.
export const STEPS_PANELS = { right: { min: 300, max: 760, initial: 380 } };

const byKey = (a, b) => String(a.key).localeCompare(String(b.key), undefined, { numeric: true }) ||
  String(a.nodeId).localeCompare(String(b.nodeId));

// Lanes in dependency order: a lane comes after every lane it depends on (`next` lists the lanes
// after one). Ties keep key order; lanes in a cycle follow in key order once nothing else is free.
export function laneOrder(flows) {
  const ids = new Map(flows.map((f) => [f.nodeId, f]));
  const before = new Map(flows.map((f) => [f.nodeId, 0]));
  for (const f of flows) for (const n of f.next || []) if (ids.has(n.nodeId) && n.nodeId !== f.nodeId) before.set(n.nodeId, before.get(n.nodeId) + 1);
  const done = new Set();
  const out = [];
  const sorted = [...flows].sort(byKey);
  while (out.length < flows.length) {
    const free = sorted.find((f) => !done.has(f.nodeId) && before.get(f.nodeId) === 0) || sorted.find((f) => !done.has(f.nodeId));
    done.add(free.nodeId);
    out.push(free);
    for (const n of free.next || []) if (ids.has(n.nodeId) && !done.has(n.nodeId)) before.set(n.nodeId, before.get(n.nodeId) - 1);
  }
  return out;
}

const text = (value) => (typeof value === 'string' ? value : JSON.stringify(value));

// What a station shows: its label (or "Step n"), the person, system and result lines, and a
// tooltip with everything, extra keys last.
export function stationText(step, index) {
  const label = step.label || S.steps.step(index + 1);
  const lines = [label];
  for (const name of ['actor', 'system', 'result']) if (step[name]) lines.push(`${S.steps.meta[name]}: ${step[name]}`);
  for (const [key, value] of Object.entries(step.extra || {})) lines.push(`${key}: ${text(value)}`);
  return { label, actor: step.actor || null, system: step.system || null, result: step.result || null, title: lines.join('\n') };
}

// Arrows of a lane: one into each next station for steps and lists, one per transition between
// known states for a state machine. `id` is what a wave names; `from`/`to` are station indexes.
export function laneArrows(flow) {
  if (flow.source === 'transitions') {
    const at = new Map((flow.states || []).map((s, i) => [s, i]));
    return (flow.transitions || []).filter((t) => at.has(t.from) && at.has(t.to))
      .map((t) => ({ id: t.path, from: at.get(t.from), to: at.get(t.to), condition: t.condition }));
  }
  return (flow.steps || []).slice(1).map((_, i) => ({ id: `seq:${i + 1}`, from: i, to: i + 1 }));
}

// Transitions of a state machine that name a state missing from content.states: they have no
// arrow to draw (`inspan validate` reports them), so the lane says how many it left out.
export function droppedTransitions(flow) {
  if (!flow || flow.source !== 'transitions') return [];
  const known = new Set(flow.states || []);
  return (flow.transitions || []).filter((t) => !known.has(t.from) || !known.has(t.to));
}

// The tooltip of a lane or child title, which may be cut with an ellipsis: the whole key and title
// first, then the description.
export function titleTooltip(flow) {
  const title = [flow.key, flow.title].filter((v) => v).join(' ');
  return [title, flow.description].filter((v) => v).join('\n');
}

// The play order from one station: each wave lists the stations first reached there, the arrows
// that reached them and the links attached to them. A last wave holds the flow-level links and the
// lanes after this one. Steps run in order; a state machine spreads along its transitions.
export function stepWaves(flow, start = 0) {
  const steps = flow.steps || [];
  const links = flow.links || [];
  const at = (path) => links.filter((l) => (l.ats || [l.at]).includes(path)).map((l) => l.edgeId);
  const waves = [];
  if (steps.length && start >= 0 && start < steps.length) {
    const arrows = laneArrows(flow);
    const seen = new Set([start]);
    let front = [start];
    waves.push({ stations: [steps[start].path], arrows: [], links: at(steps[start].path), next: [] });
    for (;;) {
      const wave = { stations: [], arrows: [], links: [], next: [] };
      const reached = [];
      for (const a of arrows) {
        if (!front.includes(a.from) || seen.has(a.to)) continue;
        wave.arrows.push(a.id);
        if (!reached.includes(a.to)) reached.push(a.to);
      }
      if (!reached.length) break;
      for (const i of reached) {
        seen.add(i);
        wave.stations.push(steps[i].path);
        wave.links.push(...at(steps[i].path));
      }
      waves.push(wave);
      front = reached;
    }
  }
  const last = { stations: [], arrows: [], links: links.filter((l) => !l.at).map((l) => l.edgeId), next: (flow.next || []).map((n) => n.nodeId) };
  if (last.links.length || last.next.length) waves.push(last);
  return waves;
}

// Per-layer counts of dependent rows, L0 → L6 then anything else: [{layer, n}].
export function layerCounts(rows, nodes) {
  const counts = new Map();
  for (const row of rows) {
    const layer = (nodes[row.nodeId] || {}).layer || '';
    counts.set(layer, (counts.get(layer) || 0) + 1);
  }
  const rank = (l) => (/^L[0-6]$/.test(l) ? Number(l[1]) : 9);
  return [...counts].map(([layer, n]) => ({ layer, n })).sort((a, b) => rank(a.layer) - rank(b.layer) || a.layer.localeCompare(b.layer));
}

// Dependent rows by depth, nearest first, each group with its layer counts: [{depth, rows, layers}].
export function dependentGroups(rows, nodes) {
  const by = new Map();
  for (const row of rows) {
    if (!by.has(row.depth)) by.set(row.depth, []);
    by.get(row.depth).push(row);
  }
  return [...by.keys()].sort((a, b) => a - b).map((depth) => ({ depth, rows: by.get(depth), layers: layerCounts(by.get(depth), nodes) }));
}

// The rows from depth 1 down to `nodeId`, following each row's `from`: how the flow reached it.
export function dependentPath(rows, nodeId) {
  const byId = new Map(rows.map((r) => [r.nodeId, r]));
  const out = [];
  for (let row = byId.get(nodeId); row && !out.includes(row); row = byId.get(row.from)) out.unshift(row);
  return out;
}

// The arrows into and out of one station: [{index, label, condition, self}]. A state that stays
// is listed once, under `out`.
export function stepMoves(flow, index) {
  const steps = flow.steps || [];
  const label = (i) => stationText(steps[i], i).label;
  const into = [];
  const out = [];
  for (const a of laneArrows(flow)) {
    const self = a.from === a.to;
    if (a.from === index) out.push({ index: a.to, label: label(a.to), condition: a.condition ?? null, self });
    else if (a.to === index) into.push({ index: a.from, label: label(a.from), condition: a.condition ?? null, self });
  }
  return { into, out };
}

// The Nodes that rest on one step: {rows, cut, layers}. The server walks each step on its own
// (flow.stepDependents): depth 1 is the Nodes whose link points at the step, then everything below
// them, so a Node shows at every step it rests on. `cut` rows were left out past the cap; `layers`
// counts all of them.
export function stepRows(flow, path) {
  const found = ((flow && flow.stepDependents) || {})[path] || {};
  return { rows: found.rows || [], cut: found.cut || 0, layers: found.layers || null };
}

// Files at one step: bound to the flow at that step (`direct`), or through a confirmed depth-1 Node
// of that step (`via` names those Nodes only, not the flow's other links).
export function stepFiles(files, path, rows) {
  const ids = new Set((rows || []).filter((r) => r.depth === 1 && r.status === 'confirmed').map((r) => r.nodeId));
  const out = [];
  for (const f of files || []) {
    const direct = Boolean(f.direct) && f.at === path;
    const via = (f.via || []).filter((id) => ids.has(id));
    if (direct || via.length) out.push({ ...f, direct, via, at: direct ? f.at : null });
  }
  return out;
}

// A lane the server could not follow at all (a broken record, or one that failed while it was read):
// how many Edges point at it, or null when its links were followed (also for a lane whose steps
// alone are unreadable). Nothing is known about what rests on such a lane, so the panel must not
// say that nothing does.
export function unfollowed(flow) {
  const n = flow && flow.broken ? flow.broken.unfollowed : null;
  return Number.isInteger(n) ? n : null;
}

// How many Nodes rest on a flow or a step in all, and how many of them the list shows.
export function dependentTotal(rows, cut = 0) {
  const shown = (rows || []).length;
  return { shown, total: shown + (cut || 0) };
}

// #steps/<lane>[/<child>][/<step n>] (n from 1) ↔ {lane, child, step (from 0)}. A bare lane is the
// hash from before steps could be picked.
export function parseStepsRoute(parts) {
  const [lane = '', a = '', b = ''] = parts || [];
  const num = (v) => (/^[1-9]\d*$/.test(v) ? Number(v) - 1 : null);
  if (num(a) !== null) return { lane: lane || null, child: null, step: num(a) };
  return { lane: lane || null, child: a || null, step: a ? num(b) : null };
}

export function stepsRoute({ lane, child = null, step = null }) {
  if (!lane) return '';
  return [lane, child, step === null || step === undefined ? null : String(step + 1)].filter((v) => v).join('/');
}

// Whether an address belongs to the steps tab. A load of this screen can end after the viewer went
// to another tab: that tab's address is not a route here and is never rewritten from here.
export const isStepsAddress = (hash) => /^#steps(\/|$)/.test(hash);

// What an address asked for that is not there: 'lane', 'child' or 'step' (the first that is
// missing), or null when everything it names is shown.
export function routeMiss(asked, shown) {
  if (asked.lane && asked.lane !== shown.lane) return 'lane';
  if (asked.child && asked.child !== shown.child) return 'child';
  if (asked.step !== null && asked.step !== undefined && asked.step !== shown.step) return 'step';
  return null;
}

const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) if (value !== undefined && value !== null) el.setAttribute(key, String(value));
  for (const child of children) if (child) el.append(child);
  return el;
}

const W = 156; // station width
const G = 34; // gap between stations, where the arrows run
const G_LABEL = 96; // the gap when a state machine labels arrows between neighbouring states
const ARC = 30; // room above (forward) and below (backward) for state-machine arcs without labels
const BAND = 16; // the height one label line takes: the box of a 10 px label is 12 to 15 px tall, by font
const APEX = 10; // how far the first level of labelled arcs rises above (or drops below) the stations
const ASCENT = 12; // of a label's box above its baseline, and
const DESCENT = 3; // below it (the tallest of the usual fonts)
const LOOP_ROOM = 70; // the widest label over a state that stays
const STEP_MS = 520;
const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

// Station box height: two label lines plus one line per person/system/result kind the lane uses.
function stationHeight(steps) {
  const kinds = ['actor', 'system', 'result'].filter((k) => steps.some((s) => s[k]));
  return 40 + kinds.length * 16;
}

// The gap between stations: wide enough for a condition label when a state machine has one on an
// arrow between neighbouring states, else the plain gap.
export function laneGap(flow, arrows = laneArrows(flow)) {
  return flow.source === 'transitions' && arrows.some((a) => a.condition && a.to === a.from + 1) ? G_LABEL : G;
}

// Where a lane row scrolls to so that a station (`left`, `width` inside the row's content) shows:
// where it is when the station is in view, else the station at the row's start with `lead` px of
// what comes before it, so the play that runs on from it shows too.
export function stationScroll({ scrollLeft, clientWidth, scrollWidth }, left, width, lead = G) {
  if (!clientWidth || (left >= scrollLeft && left + width <= scrollLeft + clientWidth)) return scrollLeft;
  return Math.max(0, Math.min(scrollWidth - clientWidth, left - lead));
}

// About how wide one character of a 10 px label is. A guess that leans wide; the screen cuts a
// label again once it can measure it (fitLabels).
function charWidth(ch) {
  const cp = ch.codePointAt(0);
  if (cp >= 0x2e80 || (cp >= 0x1100 && cp <= 0x11ff)) return 10.5; // Hangul, CJK, full-width forms
  if ('MWmw@%'.includes(ch)) return 9.5;
  if (ch >= 'A' && ch <= 'Z') return 7.2;
  if (" .,:;!|'`()[]{}ijltfrI".includes(ch)) return 3.8;
  return 5.8;
}

export function labelWidth(value) {
  let width = 0;
  for (const ch of String(value)) width += charWidth(ch);
  return width;
}

// A label cut to about `px` pixels, with … when cut.
export function fitText(value, px) {
  const chars = [...String(value)];
  let width = 0;
  for (let i = 0; i < chars.length; i += 1) {
    width += charWidth(chars[i]);
    if (width > px) return `${chars.slice(0, Math.max(1, i - 1)).join('')}…`;
  }
  return chars.join('');
}

// Levels for the arcs on one side of a lane, nearest first: an arc goes one level further out than
// every shorter arc whose span it shares. Arcs of one level therefore never share a stretch, and
// their labels, each inside its own span, never meet. Sets `level` (from 1) on each {lo, hi} item
// and returns the number of levels.
function arcLevels(items) {
  const placed = [];
  const order = items.map((item, i) => ({ item, i })).sort((p, q) => (p.item.hi - p.item.lo) - (q.item.hi - q.item.lo) || p.item.lo - q.item.lo || p.i - q.i);
  for (const { item } of order) {
    let k = 0;
    while (placed[k] && placed[k].some(([lo, hi]) => item.lo < hi && lo < item.hi)) k += 1;
    (placed[k] = placed[k] || []).push([item.lo, item.hi]);
    item.level = k + 1;
  }
  return placed.length;
}

// Where the arrows of one lane and their condition labels go: {gap, top, bottom, paths}. `top` and
// `bottom` are the room above and below the stations; `paths` maps an arrow id to {d, label}, and a
// label is {x, y (baseline), room, full, count} or null. No two label boxes share a place:
// - arrows between neighbouring states run side by side in the gap, each label over its own line;
//   when the station is too low for that many lines, one label counts them (`count`, `full` lists all);
// - jumps forward and states that stay arc above the stations, ways back below, each on its own
//   level (arcLevels) with the label over (under) its top, inside its own span.
// Steps and lists get plain arrows, and a side without any label keeps its low arcs.
export function arrowLayout(flow, height, arrows = laneArrows(flow)) {
  const gap = laneGap(flow, arrows);
  const x = (i) => i * (W + gap);
  const centre = (i) => x(i) + W / 2;
  const width = x(Math.max((flow.steps || []).length - 1, ...arrows.map((a) => Math.max(a.from, a.to)), 0)) + W;
  const mid = height / 2;
  const r1 = (v) => Math.round(v * 10) / 10;
  const made = new Map(); // arrow id → {d: (top) => path, label} with y from the stations' top edge
  if (flow.source !== 'transitions') {
    for (const a of arrows) made.set(a.id, { d: (top) => `M${x(a.from) + W} ${top + mid} L${x(a.to)} ${top + mid}`, label: null });
    return finish(made, gap, 4, 4);
  }
  let top = 4;
  let bottom = 4;

  // Neighbouring states: the arrows of one gap side by side.
  const gaps = new Map();
  for (const a of arrows) if (a.to === a.from + 1) gaps.set(a.from, [...(gaps.get(a.from) || []), a]);
  const fit = Math.max(1, Math.floor((mid - 8) / (BAND / 2)) + 1); // lines whose labels stay clear of the arcs above
  for (const [from, group] of gaps) {
    const n = group.length;
    const said = group.filter((a) => a.condition);
    const one = n > fit && said.length > 0; // too many lines for a label each: one label counts them
    const lo = one ? ASCENT + DESCENT + 5 : 4;
    const step = n <= fit ? BAND : (height - 4 - lo) / (n - 1);
    const first = n <= fit ? mid - ((n - 1) * BAND) / 2 : lo;
    const at = { x: x(from) + W + gap / 2, room: gap - 6 };
    group.forEach((a, j) => {
      const y = first + j * step;
      let label = null;
      if (one) label = a === said[0] ? { ...at, y: ASCENT, full: said.map((c) => text(c.condition)).join('\n'), count: said.length } : null;
      else if (a.condition) label = { ...at, y: y - DESCENT - 1, full: text(a.condition), count: 0 };
      if (label) top = Math.max(top, ASCENT - label.y);
      made.set(a.id, { d: (t) => `M${x(a.from) + W} ${r1(t + y)} L${x(a.to)} ${r1(t + y)}`, label });
    });
  }

  // Above the stations: jumps forward and states that stay.
  const above = arrows.filter((a) => a.to === a.from || a.to > a.from + 1).map((a) => {
    if (a.to !== a.from) return { a, lo: centre(a.from) + 12, hi: centre(a.to) - 12 };
    const cx = x(a.from) + W - 18;
    if (!a.condition) return { a, loop: true, lo: cx - 15, hi: cx + 15 };
    // The label is centred over the loop, pulled in where it would leave the drawing (the last state).
    const at = Math.min(cx, width - LOOP_ROOM / 2);
    return { a, loop: true, at, lo: at - LOOP_ROOM / 2 - 3, hi: Math.max(cx + 12, at + LOOP_ROOM / 2) + 3 };
  });
  if (above.some((item) => item.a.condition)) {
    top = Math.max(top, APEX + (arcLevels(above) - 1) * BAND + DESCENT + 1 + ASCENT);
    for (const { a, loop, at, lo, hi, level } of above) {
      const rise = APEX + (level - 1) * BAND;
      const c = rise / 0.75; // a curve with both handles at c tops out at three quarters of it
      const [xa, xb] = loop ? [x(a.from) + W - 30, x(a.from) + W - 6] : [lo, hi];
      made.set(a.id, {
        d: (t) => `M${xa} ${t} C${xa} ${r1(t - c)} ${xb} ${r1(t - c)} ${xb} ${t}`,
        label: a.condition ? { x: loop ? at : (xa + xb) / 2, y: -rise - DESCENT - 1, room: loop ? LOOP_ROOM : xb - xa - 6, full: text(a.condition), count: 0 } : null,
      });
    }
  } else if (above.length) {
    top = Math.max(top, ARC);
    for (const { a, loop, lo, hi } of above) {
      const c = loop ? 20 : Math.min(ARC - 4, 10 + 4 * (a.to - a.from));
      const [xa, xb] = loop ? [x(a.from) + W - 30, x(a.from) + W - 6] : [lo, hi];
      made.set(a.id, { d: (t) => `M${xa} ${t} C${xa} ${t - c} ${xb} ${t - c} ${xb} ${t}`, label: null });
    }
  }

  // Below the stations: the ways back.
  const below = arrows.filter((a) => a.to < a.from).map((a) => ({ a, lo: centre(a.to) + 12, hi: centre(a.from) - 12 }));
  if (below.some((item) => item.a.condition)) {
    bottom = Math.max(bottom, APEX + (arcLevels(below) - 1) * BAND + 1 + ASCENT + DESCENT);
    for (const { a, lo, hi, level } of below) {
      const drop = APEX + (level - 1) * BAND;
      const c = drop / 0.75;
      made.set(a.id, {
        d: (t) => `M${hi} ${t + height} C${hi} ${r1(t + height + c)} ${lo} ${r1(t + height + c)} ${lo} ${t + height}`,
        label: a.condition ? { x: (lo + hi) / 2, y: height + drop + 1 + ASCENT, room: hi - lo - 6, full: text(a.condition), count: 0 } : null,
      });
    }
  } else if (below.length) {
    bottom = Math.max(bottom, ARC);
    for (const { a, lo, hi } of below) {
      const c = Math.min(ARC - 4, 10 + 4 * (a.from - a.to));
      made.set(a.id, { d: (t) => `M${hi} ${t + height} C${hi} ${t + height + c} ${lo} ${t + height + c} ${lo} ${t + height}`, label: null });
    }
  }
  return finish(made, gap, top, bottom);
}

function finish(made, gap, top, bottom) {
  const paths = new Map();
  for (const [id, { d, label }] of made) paths.set(id, { d: d(top), label: label ? { ...label, y: top + label.y } : null });
  return { gap, top, bottom, paths };
}

// What a label shows: its condition cut to its room, or how many conditions it stands for.
export function labelText(label) {
  return label.count ? S.steps.conditions(label.count) : fitText(label.full, label.room);
}

// The box a label takes, by the layout's own measures: what the layout keeps apart.
export function labelBox(label) {
  const width = Math.min(label.room, labelWidth(labelText(label)));
  return { left: label.x - width / 2, right: label.x + width / 2, top: label.y - ASCENT, bottom: label.y + DESCENT };
}

export class StepsScreen {
  constructor(root, { openNode, openFlow, toast, layerNames = {} }) {
    this.root = root;
    this.openNode = openNode;
    this.openFlow = openFlow;
    this.toast = toast;
    this.layerNames = layerNames;
    this.hash = null;
    this.selected = null;
    this.focus = { child: null, step: null }; // inside the selected lane: an L3 child and/or a step index
    this.timers = [];
    this.rows = new Map(); // row id (lane nodeId, or lane/child) → {flow, stations, arrows, dots, el}
    this.nodes = {};
    this.opened = new Set(); // dependent rows unfolded in the side panel
    // One separator and toggle for the screen's life; each render puts them back in place.
    this.splitter = h('div', { class: 'splitter', id: 'split-steps', role: 'separator', 'aria-orientation': 'vertical', tabindex: '0',
      'aria-controls': 'steps-side', 'aria-label': S.steps.resize, title: S.resizeTitle });
    this.toggle = h('button', { type: 'button', class: 'icon stoggle', 'aria-controls': 'steps-side' },
      h('span', { class: 'panel-icon right', 'aria-hidden': 'true' }));
    this.panels = new Panels({ main: root, splitters: { right: this.splitter }, toggles: { right: this.toggle },
      labels: S.steps.panelToggle, ranges: STEPS_PANELS, store: 'inspan:steps-panels' });
    // One observer for every lane row: coming back to the tab resizes all rows at once, and they
    // are measured together, then marked together (one layout, not one per lane).
    this.rowSizes = typeof ResizeObserver === 'function' ? new ResizeObserver((entries) => this.markOverflow(entries.map((e) => e.target))) : null;
  }

  // Cuts every label of a row that is wider than its room. The layout guesses widths and fonts
  // differ, so each label is measured once, the first time its row shows.
  fitLabels(row) {
    for (const el of row.querySelectorAll('text.slabel:not([data-fit])')) {
      if (typeof el.getComputedTextLength !== 'function' || !el.getComputedTextLength()) return; // not drawn yet: next time
      el.dataset.fit = '1';
      const room = Number(el.dataset.room);
      const node = el.firstChild;
      let chars = [...node.textContent];
      while (chars.length > 2 && el.getComputedTextLength() > room) {
        chars = chars.slice(0, chars[chars.length - 1] === '…' ? -2 : -1);
        node.textContent = `${chars.join('')}…`;
        chars.push('…');
      }
    }
  }

  // Marks the rows whose stations run past an edge (the CSS fades that edge; see dom.mjs overflowSides).
  markOverflow(rows) {
    const sides = rows.map((el) => overflowSides(el.scrollLeft, el.scrollWidth, el.clientWidth));
    for (const el of rows) if (el.clientWidth) this.fitLabels(el);
    rows.forEach((el, i) => {
      el.classList.toggle('more-left', sides[i].left);
      el.classList.toggle('more-right', sides[i].right);
    });
  }

  show(force = false) {
    if (!force && this.hash && this.root.childElementCount) return Promise.resolve();
    if (!this.loading) this.loading = this.load().finally(() => { this.loading = null; });
    return this.loading;
  }

  async load() {
    clear(this.root, h('div', { class: 'loading big', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), S.steps.loading));
    let payload;
    try {
      payload = await api('/api/steps');
    } catch (error) {
      clear(this.root, errorBox(error));
      return;
    }
    this.hash = payload.gui.snapshotHash;
    this.render(payload);
  }

  render({ result, gui }) {
    this.stop();
    this.cli = gui.cli;
    this.flows = laneOrder(result.flows);
    this.byId = new Map(this.flows.map((f) => [f.nodeId, f]));
    this.nodes = result.nodes || {};
    this.rows = new Map();
    if (this.rowSizes) this.rowSizes.disconnect(); // the rows of the last draw are gone
    this.side = h('aside', { class: 'fside sside', id: 'steps-side', 'aria-label': S.steps.side });
    const head = h('h4', null, h('span', null, S.steps.title), h('span', { class: 'sub' }, S.steps.sub), this.toggle);
    const chips = result.chips.length ? h('details', { class: 'schips' }, h('summary', null, `${S.steps.chips} ${result.chips.length}`),
      result.chips.map((c) => h('button', { type: 'button', class: 'fchip', style: { '--c': layerVar('L1') }, title: `${c.type} · ${c.title}`,
        onclick: () => this.openNode(c.nodeId) }, c.key))) : null;
    const note = result.brokenLinks ? h('p', { class: 'note snote' }, S.steps.brokenLinks(result.brokenLinks)) : null;
    if (!this.flows.length) {
      this.list = null;
      clear(this.root, h('section', { class: 'fmapwrap sempty' }, head, h('div', { class: 'body' },
        h('p', null, S.steps.empty), h('p', { class: 'note' }, S.steps.emptyHint), cliButton(gui.cli.list, this.toast), chips)));
      return;
    }
    this.list = h('ol', { class: 'slanes', 'aria-label': S.steps.title }, this.flows.map((f) => this.drawLane(f)));
    clear(this.root, h('section', { class: 'fbody sbody' },
      h('div', { class: 'fmapwrap' }, head, h('div', { class: 'sscroll' }, chips, note, this.list)),
      this.splitter, this.side));
    if (!this.rowSizes) setTimeout(() => this.markOverflow([...this.list.querySelectorAll('.srow')]), 0);
    const before = this.route;
    this.select(this.selected && this.byId.has(this.selected) ? this.selected : null, { push: false, play: false, ...this.focus });
    // The picked lane, child or step may be gone from the new snapshot: the address follows what is shown.
    if (this.route !== before && isStepsAddress(location.hash)) this.writeHash();
  }

  // The hash after #steps/ for what is picked.
  get route() {
    return stepsRoute({ lane: this.selected, ...this.focus });
  }

  writeHash() {
    history.replaceState(null, '', this.route ? `#steps/${this.route}` : '#steps');
  }

  // Opens what a #steps address names. When its lane, L3 child or step is not there, the nearest
  // thing that is gets shown (the child's lane, the flow of the step), the address is rewritten to
  // match and a notice says what was not found. With another tab's address open there is no route
  // to open: nothing is picked, written or said.
  openRoute(parts, options = {}) {
    if (!isStepsAddress(location.hash)) return;
    const r = parseStepsRoute(parts);
    this.select(r.lane, { ...options, child: r.child, step: r.step });
    const miss = routeMiss(r, { lane: this.selected, ...this.focus });
    if (!miss) return;
    this.writeHash();
    this.toast(S.steps.routeMiss[miss], 'info');
  }

  // --- drawing ------------------------------------------------------------------------------
  drawLane(flow) {
    const next = (flow.next || []).filter((n) => this.byId.has(n.nodeId));
    const header = h('div', { class: 'shead' },
      h('button', { type: 'button', class: 'stitle', 'aria-pressed': 'false', title: titleTooltip(flow),
        onclick: () => this.select(flow.nodeId, { start: 0 }) },
      h('b', null, flow.key), ' ', h('span', null, flow.title || S.broken.label)),
      h('span', { class: 'stype' }, flow.type || ''),
      h('span', { class: `ssource ${flow.source}`, title: this.sourceTitle(flow) }, flow.broken ? S.steps.brokenTag : S.steps.source[flow.source]),
      this.droppedTag(flow),
      next.length ? h('span', { class: 'snext' }, h('small', null, S.steps.next),
        next.map((n) => h('button', { type: 'button', class: `fchip ${n.status}`, 'data-next': n.nodeId, style: { '--c': layerVar('L1') },
          title: S.steps.nextTitle(this.byId.get(n.nodeId).title || '', n.status),
          onclick: () => this.select(n.nodeId, { start: 0, scroll: true }) }, this.byId.get(n.nodeId).key))) : null);
    const li = h('li', { class: `slane ${flow.broken ? 'broken' : ''}`, 'data-id': flow.nodeId }, header, this.drawBody(flow, flow.nodeId));
    const children = flow.children || [];
    if (children.length) {
      li.append(h('details', { class: 'schildren', ontoggle: (event) => this.markOverflow([...event.target.querySelectorAll('.srow')]) },
        h('summary', null, S.steps.children(children.length)),
        children.map((c) => h('div', { class: 'schild' },
          h('div', { class: 'shead' },
            h('button', { type: 'button', class: 'link schildtitle', 'aria-pressed': 'false', 'data-child': c.nodeId, title: titleTooltip(c),
              onclick: () => this.select(flow.nodeId, { child: c.nodeId }) }, h('b', null, c.key), ' ', c.title),
            h('span', { class: `stype ${c.status}` }, `${c.edgeType}${c.status === 'suggested' ? ` · ${S.steps.suggested}` : ''}`),
            h('span', { class: `ssource ${c.source}`, title: this.sourceTitle(c) }, c.broken ? S.steps.brokenTag : S.steps.source[c.source]),
            this.droppedTag(c)),
          this.drawBody(c, `${flow.nodeId}/${c.nodeId}`)))));
    }
    return li;
  }

  // "from → to (condition)" of the transitions a state machine could not draw, one per line.
  droppedLines(flow) {
    return droppedTransitions(flow).map((t) => `${text(t.from)} → ${text(t.to)}${t.condition ? ` (${text(t.condition)})` : ''}`);
  }

  // A warning mark next to the lane's source tag when transitions were left out; the tooltip lists them.
  droppedTag(flow) {
    const lines = this.droppedLines(flow);
    return lines.length ? h('span', { class: 'swarn', title: [S.steps.droppedTitle, ...lines].join('\n') }, S.steps.dropped(lines.length)) : null;
  }

  sourceTitle(flow) {
    if (flow.broken) return `${flow.broken.code}: ${flow.broken.message}`;
    return flow.source === 'list' ? S.steps.guessNote(flow.listKey || '') : S.steps.sourceTitle[flow.source];
  }

  // The stations of one lane or child, or what stands in for them (a broken note, the no-steps hint).
  drawBody(flow, rowId) {
    if (flow.broken) {
      return h('p', { class: 'sbroken' }, h('b', null, flow.broken.code), ' ', flow.broken.message,
        flow.broken.path ? h('code', null, ` ${flow.broken.path}`) : null);
    }
    const steps = flow.steps || [];
    if (!steps.length) {
      return h('div', { class: 'snone' }, flow.description ? h('p', { class: 'sdesc' }, flow.description) : null,
        h('p', { class: 'note' }, S.steps.noSteps(flow.rules || 0), ' ', S.steps.addSteps), cliButton(this.cli.change, this.toast));
    }
    const height = stationHeight(steps);
    const arrows = laneArrows(flow);
    const { gap, top, bottom, paths: laid } = arrowLayout(flow, height, arrows);
    const width = steps.length * (W + gap) - gap;
    const total = top + height + bottom;
    const paths = new Map();
    const lines = svg('g', { class: 'sarrows' });
    const labels = svg('g', { class: 'slabels' }); // over every arrow, so a crossing arc never hides a letter
    for (const a of arrows) {
      const { d, label } = laid.get(a.id);
      const path = svg('path', { d, class: a.condition ? 'sarrow cond' : 'sarrow' });
      paths.set(a.id, path);
      lines.append(path);
      // The condition shows on the arrow, cut to fit; the whole text is the tooltip of both.
      if (a.condition) path.append(svg('title', null, document.createTextNode(text(a.condition))));
      if (!label) continue;
      labels.append(svg('text', { class: 'slabel', x: label.x, y: label.y, 'text-anchor': 'middle', 'data-room': label.room },
        document.createTextNode(labelText(label)),
        svg('title', null, document.createTextNode(label.full))));
    }
    const dots = svg('g', { class: 'fdots' });
    const stations = new Map();
    const boxes = steps.map((step, i) => {
      const t = stationText(step, i);
      const box = h('button', { type: 'button', class: 'sstation', 'data-path': step.path, title: t.title, 'aria-pressed': 'false',
        style: { left: `${i * (W + gap)}px`, top: `${top}px`, width: `${W}px`, height: `${height}px` },
        onclick: () => this.pick(rowId, i) },
      h('span', { class: 'sn' }, String(i + 1)), h('b', null, t.label),
      ['actor', 'system', 'result'].map((k) => (t[k] ? h('small', { class: `sm ${k}` }, h('i', null, S.steps.meta[k]), ' ', t[k]) : null)),
      step.extra ? h('span', { class: 'sx', 'aria-hidden': 'true' }, '+') : null);
      stations.set(step.path, box);
      return box;
    });
    const el = h('div', { class: 'sflow', style: { width: `${width}px`, height: `${total}px` } },
      svg('svg', { class: 'flines', width, height: total, viewBox: `0 0 ${width} ${total}`, 'aria-hidden': 'true' }, lines, labels, dots), boxes);
    this.rows.set(rowId, { flow, stations, paths, dots, el });
    const row = h('div', { class: 'srow' }, el);
    row.addEventListener('scroll', () => this.markOverflow([row]), { passive: true });
    if (this.rowSizes) this.rowSizes.observe(row);
    return row;
  }

  // --- selection and play -------------------------------------------------------------------
  // Pick a lane, optionally one of its L3 children and/or a step of that row; plays from the step.
  select(id, { push = true, start = null, scroll = false, play = true, child = null, step = null } = {}) {
    if (!this.list) return;
    const picked = id && this.byId.has(id) ? id : null;
    if (picked !== this.selected) this.opened = new Set(); // rows unfold per lane
    this.selected = picked;
    const lane = picked && this.byId.get(picked);
    const kid = lane && child ? (lane.children || []).find((c) => c.nodeId === child) : null;
    const flow = kid || lane;
    // A step number belongs to the row it was asked for: when that child is not there, the lane's
    // step of the same number is something else and stays unpicked.
    const index = child && !kid ? null : step;
    this.focus = { child: kid ? kid.nodeId : null, step: flow && Number.isInteger(index) && index >= 0 && index < (flow.steps || []).length ? index : null };
    if (push) this.writeHash();
    for (const li of this.list.children) {
      const on = li.dataset.id === this.selected;
      li.classList.toggle('on', on);
      li.querySelector('.stitle').setAttribute('aria-pressed', String(on && !this.focus.child && this.focus.step === null));
      if (!on) continue;
      // A picked L3 child sits in the lane's folded list: unfold it, or nothing in the lane shows the pick.
      const title = this.focus.child ? [...li.querySelectorAll('.schildtitle')].find((el) => el.dataset.child === this.focus.child) : null;
      if (title) title.closest('details').open = true;
      if (scroll) this.bringIntoView(title ? title.closest('.schild') : li);
    }
    this.markFocus();
    if (this.focus.step !== null) this.revealStation(this.rowId(), this.focus.step);
    const inSide = this.side.contains(document.activeElement);
    this.renderSide();
    // The rebuilt panel loses the pressed button: keep the keyboard inside it. A pick from the
    // list (step or child) brings the panel into view when it sits below the lanes (narrow screens).
    if (inSide) this.side.querySelector('h4').focus();
    else if (push && !scroll && (child || step !== null)) this.revealSide();
    if (this.selected && play) this.play(this.rowId(), this.focus.step ?? start ?? 0);
    else this.stop();
  }

  // Scrolls a lane (or the picked child in it) into view: smoothly when it is near, at once when it
  // is screens away. Lanes off the screen are not laid out yet (content-visibility in app.css), so a
  // long smooth scroll would aim at a place that moves while the lanes on the way take their real
  // height; after a jump the lane itself has its real height one frame later, hence the second call.
  bringIntoView(el) {
    const r = el.getBoundingClientRect();
    const near = r.bottom > -window.innerHeight && r.top < 2 * window.innerHeight;
    el.scrollIntoView({ block: 'nearest', behavior: near && !reduced() ? 'smooth' : 'auto' });
    if (!near) requestAnimationFrame(() => el.scrollIntoView({ block: 'nearest' }));
  }

  revealSide() {
    const r = this.side.getBoundingClientRect();
    if (r.top >= window.innerHeight || r.bottom <= 0) this.side.scrollIntoView({ block: 'start' });
  }

  // Scrolls a lane row sideways until one of its stations shows: the picked one, or where a play starts.
  revealStation(rowId, index) {
    const row = this.rows.get(rowId);
    const step = row && (row.flow.steps || [])[index];
    if (!step) return;
    const box = row.stations.get(step.path);
    const scroller = row.el.parentElement;
    const left = stationScroll(scroller, box.offsetLeft, box.offsetWidth);
    if (left !== scroller.scrollLeft) scroller.scrollTo({ left, behavior: reduced() ? 'auto' : 'smooth' });
  }

  // The row id of what is picked: the lane, or lane/child.
  rowId() {
    return this.focus.child ? `${this.selected}/${this.focus.child}` : this.selected;
  }

  // A station of a lane row or a child row (lane/child): shows that step and plays from it.
  pick(rowId, index) {
    const [lane, child] = rowId.split('/');
    this.select(lane, { child: child || null, step: index });
  }

  // The picked station and child title stay pressed until another pick.
  markFocus() {
    const row = this.selected ? this.rowId() : null;
    for (const [id, r] of this.rows) {
      (r.flow.steps || []).forEach((step, i) => {
        const on = id === row && i === this.focus.step;
        const box = r.stations.get(step.path);
        box.setAttribute('aria-pressed', String(on));
        box.classList.toggle('pick', on);
      });
    }
    for (const el of this.list.querySelectorAll('.schildtitle')) {
      const on = el.closest('.slane').dataset.id === this.selected && el.dataset.child === this.focus.child && this.focus.step === null;
      el.setAttribute('aria-pressed', String(on));
    }
  }

  stop() {
    for (const t of this.timers) clearTimeout(t);
    this.timers = [];
    for (const row of this.rows.values()) {
      row.dots.replaceChildren();
      row.el.classList.remove('picked');
      for (const s of row.stations.values()) s.classList.remove('hit', 'origin');
      for (const p of row.paths.values()) p.classList.remove('run');
    }
    if (this.list) for (const el of this.list.querySelectorAll('.hit')) el.classList.remove('hit');
    if (this.side) for (const el of this.side.querySelectorAll('.hit')) el.classList.remove('hit');
  }

  later(ms, fn) {
    this.timers.push(setTimeout(fn, ms));
  }

  // Walk one row from station `start`: each wave lights after the dots running into it arrive.
  // A lane's own play also selects it; a child row plays inside its lane's selection.
  play(rowId, start = 0) {
    const row = this.rows.get(rowId);
    const laneId = rowId.split('/')[0];
    if (laneId !== this.selected) this.select(laneId, { play: false });
    this.stop();
    const isLane = !rowId.includes('/');
    const lane = this.byId.get(laneId);
    const flow = row ? row.flow : isLane ? lane : (lane.children || []).find((c) => c.nodeId === rowId.split('/')[1]);
    if (!flow) return;
    // A lane lights its links and next lanes even with no stations (and so no row); a child lights its own links.
    const waves = stepWaves(isLane ? flow : { ...flow, next: [] }, start);
    if (row) row.el.classList.add('picked');
    this.revealStation(rowId, start);
    const still = reduced();
    waves.forEach((wave, i) => {
      const fire = () => {
        for (const id of wave.arrows) {
          const path = row.paths.get(id);
          path.classList.add('run');
          if (!still && i) this.dot(row, path);
        }
        const land = () => {
          for (const path of wave.stations) {
            const box = row.stations.get(path);
            box.classList.add('hit');
            if (!i) box.classList.add('origin');
          }
          for (const id of wave.links) for (const el of this.side.querySelectorAll(`[data-edges~="${id}"]`)) el.classList.add('hit');
          for (const id of wave.next) {
            const lane = this.list.querySelector(`.slane[data-id="${id}"]`);
            if (lane) lane.classList.add('hit');
            for (const el of this.list.querySelectorAll(`.slane[data-id="${laneId}"] [data-next="${id}"]`)) el.classList.add('hit');
          }
        };
        if (still || !i || !wave.arrows.length) land();
        else this.later(STEP_MS, land);
      };
      if (still) fire();
      else this.later(i * STEP_MS + 120, fire);
    });
  }

  dot(row, path) {
    const motion = svg('animateMotion', { dur: `${STEP_MS}ms`, fill: 'freeze', begin: 'indefinite', path: path.getAttribute('d') });
    const dot = svg('circle', { r: 3.5, class: 'fdot' }, motion);
    row.dots.append(dot);
    if (typeof motion.beginElement === 'function') motion.beginElement();
    this.later(STEP_MS + 260, () => dot.remove());
  }

  // --- side panel ---------------------------------------------------------------------------
  renderSide() {
    const lane = this.selected && this.byId.get(this.selected);
    if (!lane) {
      clear(this.side, h('h4', { tabindex: '-1' }, h('span', null, S.steps.side)), h('div', { class: 'body' }, h('p', { class: 'note' }, S.steps.pickHint)));
      return;
    }
    const kid = this.focus.child ? (lane.children || []).find((c) => c.nodeId === this.focus.child) : null;
    const flow = kid || lane;
    const stepLabel = new Map((flow.steps || []).map((s, i) => [s.path, stationText(s, i).label]));
    const step = this.focus.step;
    clear(this.side,
      h('h4', { tabindex: '-1' }, h('span', null, step === null ? S.steps.side : S.steps.stepSide), h('button', { type: 'button', class: 'ghost small',
        'aria-label': S.steps.close, title: S.steps.close, onclick: () => this.select(null) }, '×')),
      h('div', { class: 'body' }, step === null ? this.flowPanel(lane, kid, stepLabel) : this.stepPanel(lane, kid, step, stepLabel)));
  }

  // Whose flow this is: the lane, or a child with the lane it belongs to.
  flowHead(lane, kid) {
    const flow = kid || lane;
    return [
      kid ? h('p', { class: 'note sof' }, S.steps.childOf(lane.key, kid.edgeType, kid.status === 'suggested')) : null,
      h('p', { class: 'fstart', style: { '--c': layerVar(kid ? 'L3' : 'L1') } }, h('b', null, flow.key), ' ', flow.title || ''),
    ];
  }

  // A lane or a child as a whole: what rests on it by depth, its files, play and open.
  flowPanel(lane, kid, stepLabel) {
    const flow = kid || lane;
    const files = flow.files || [];
    const rows = flow.dependents || [];
    const lost = unfollowed(flow);
    const dropped = this.droppedLines(flow);
    return [
      this.flowHead(lane, kid),
      flow.broken ? h('p', { class: 'sbroken' }, h('b', null, flow.broken.code), ' ', flow.broken.message) : null,
      flow.description ? h('p', { class: 'summary' }, flow.description) : null,
      // Unreadable steps leave the links intact: they are listed, all for the whole flow. A record
      // that could not be followed lists nothing and says so.
      flow.broken ? h('p', { class: 'note' }, lost === null ? S.steps.brokenStepsNote : S.steps.unfollowed(lost)) : null,
      dropped.length ? h('div', { class: 'swarnbox' }, h('p', null, h('b', null, S.steps.dropped(dropped.length)), ' ', S.steps.droppedTitle),
        h('ul', null, dropped.map((line) => h('li', null, line)))) : null,
      lost === null ? [
        h('h5', null, S.steps.links, h('small', null, ` ${dependentTotal(rows, flow.dependentsCut).total}`)),
        rows.length ? this.dependents(flow, rows, stepLabel, flow.dependentsCut, flow.dependentsLayers) : h('p', { class: 'note' }, S.steps.noLinks),
        h('h5', null, S.steps.files, h('small', null, ` ${files.length}`)),
        files.length ? this.fileList(files, stepLabel) : h('p', { class: 'note' }, S.steps.noFiles),
      ] : null,
      h('div', { class: 'factions' },
        flow.steps && flow.steps.length ? h('button', { type: 'button', onclick: () => this.play(this.rowId(), 0) }, S.steps.replay) : null,
        kid ? h('button', { type: 'button', onclick: () => this.select(lane.nodeId, { play: false }) }, S.steps.wholeLane) : null,
        // A broken record is not a Node of the model: the Connections screen has nothing to open for it.
        flow.broken && flow.broken.code === 'BROKEN_RECORD' ? null
          : h('button', { type: 'button', class: 'primary', onclick: () => this.openFlow(flow.nodeId) }, S.steps.openFlow)),
    ];
  }

  // One step: its number and label, person/system/result and other values, the arrows in and out
  // (each picks that step), what rests on this step and its files, then the way back.
  stepPanel(lane, kid, index, stepLabel) {
    const flow = kid || lane;
    const steps = flow.steps;
    const step = steps[index];
    const t = stationText(step, index);
    const moves = stepMoves(flow, index);
    const { rows, cut, layers } = stepRows(flow, step.path);
    const files = stepFiles(flow.files, step.path, rows);
    const state = flow.source === 'transitions';
    const meta = ['actor', 'system', 'result'].filter((k) => t[k]).map((k) => [S.steps.meta[k], t[k]]);
    const extra = Object.entries(step.extra || {});
    const move = (m) => h('li', null,
      h('button', { type: 'button', class: 'link', onclick: () => this.select(lane.nodeId, { child: this.focus.child, step: m.index }) },
        h('span', { class: 'sn' }, String(m.index + 1)), ' ', m.self ? S.steps.stay : m.label),
      m.condition ? h('small', null, text(m.condition)) : null);
    const moveList = (title, list, none) => [h('h5', null, title, h('small', null, ` ${list.length}`)),
      list.length ? h('ul', { class: 'smoves' }, list.map(move)) : h('p', { class: 'note' }, none)];
    return [
      this.flowHead(lane, kid),
      h('div', { class: 'sstep', style: { '--c': layerVar(kid ? 'L3' : 'L1') } },
        h('small', null, S.steps.stepOf(index + 1, steps.length, state)), h('b', null, t.label)),
      meta.length || extra.length ? h('dl', { class: 'smeta' },
        [...meta, ...extra.map(([k, v]) => [k, text(v)])].map(([k, v]) => [h('dt', null, k), h('dd', null, v)])) : null,
      moveList(state ? S.steps.intoState : S.steps.into, moves.into, S.steps.noInto),
      moveList(state ? S.steps.outState : S.steps.out, moves.out, S.steps.noOut),
      h('h5', null, S.steps.stepLinks, h('small', null, ` ${dependentTotal(rows, cut).total}`)),
      rows.length ? this.dependents(flow, rows, stepLabel, cut, layers)
        : h('p', { class: 'note' }, S.steps.noStepLinks((flow.dependents || []).filter((r) => r.depth === 1).length)),
      h('h5', null, S.steps.files, h('small', null, ` ${files.length}`)),
      files.length ? this.fileList(files, stepLabel) : h('p', { class: 'note' }, S.steps.noStepFiles),
      rows.length || files.length ? null : h('p', { class: 'note' }, S.steps.stepLinkHint),
      h('div', { class: 'factions' },
        h('button', { type: 'button', onclick: () => this.play(this.rowId(), index) }, S.steps.replayHere),
        h('button', { type: 'button', class: 'primary', onclick: () => this.select(lane.nodeId, { child: this.focus.child, play: false }) },
          kid ? S.steps.wholeChild : S.steps.wholeFlow),
        kid ? h('button', { type: 'button', onclick: () => this.select(lane.nodeId, { play: false }) }, S.steps.wholeLane) : null),
    ];
  }

  fileList(files, stepLabel) {
    return h('ul', { class: 'sfiles' }, files.map((f) => h('li', { title: f.nodePath || '' },
      h('code', null, f.path), ' ', h('small', null, `${f.relation} · ${f.direct ? S.steps.direct : S.steps.via(f.via.length)}`),
      f.at ? h('small', { class: 'sat' }, ` · ${stepLabel.get(f.at) || f.at}`) : null)));
  }

  layerTag(layer, n = null) {
    const name = /^L[0-6]$/.test(layer) ? `${layer} ${this.layerNames[layer] || ''}`.trim() : S.otherLayer;
    return h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, name, n === null ? null : h('b', null, ` ${n}`));
  }

  // Every Node resting on the flow (or on one step), by depth: layer counts on top, then one
  // unfolding row per Node. Past the cap the counts still cover every Node (`layers` from the
  // server) and a note before the rows says how many are listed.
  dependents(flow, rows, stepLabel, cut = 0, layers = null) {
    const groups = dependentGroups(rows, this.nodes);
    const { shown, total } = dependentTotal(rows, cut);
    return [
      h('div', { class: 'slayers', 'aria-label': S.steps.byLayer },
        (cut && layers ? layers : layerCounts(rows, this.nodes)).map((c) => this.layerTag(c.layer, c.n))),
      cut ? h('p', { class: 'note sdnote scut' }, S.steps.cutTop(shown, total)) : null,
      groups.length > 1 ? h('p', { class: 'note sdnote' }, S.steps.deeperNote) : null,
      groups.map((g) => h('section', { class: 'sdepth' },
        h('div', { class: 'sdepthhead' }, h('b', null, S.steps.depth(g.depth)), h('small', null, S.steps.depthSub(g.depth, g.rows.length)),
          g.layers.length > 1 ? h('span', { class: 'slayers small' }, g.layers.map((c) => this.layerTag(c.layer, c.n))) : null),
        h('ul', { class: 'sdeps' }, g.rows.map((row) => this.dependentRow(flow, row, rows, stepLabel))))),
      cut ? h('p', { class: 'note' }, S.steps.cut(cut)) : null,
    ];
  }

  dependentRow(flow, row, rows, stepLabel) {
    const node = this.nodes[row.nodeId] || { key: row.nodeId, title: '', layer: null, lifecycle: null, summary: null, files: [] };
    const files = node.files || [];
    const detailId = `sdep-${flow.nodeId}-${row.nodeId}`;
    const open = this.opened.has(row.nodeId);
    const li = h('li', { class: `sdep ${row.status}${open ? ' open' : ''}`, 'data-node': row.nodeId, 'data-depth': String(row.depth),
      'data-edges': (row.edges || []).join(' '), style: { '--c': layerVar(node.layer), '--ct': layerTextVar(node.layer) } });
    const more = h('div', { class: 'sdmore', id: detailId, hidden: !open });
    const head = h('button', { type: 'button', class: 'sdhead', 'aria-expanded': String(open), 'aria-controls': detailId,
      title: open ? S.steps.collapse : S.steps.expand,
      onclick: () => {
        const now = !this.opened.has(row.nodeId);
        if (now) this.opened.add(row.nodeId); else this.opened.delete(row.nodeId);
        li.classList.toggle('open', now);
        head.setAttribute('aria-expanded', String(now));
        head.title = now ? S.steps.collapse : S.steps.expand;
        more.hidden = !now;
        if (now && !more.childElementCount) this.fillMore(more, flow, row, rows, node, stepLabel);
      } },
    h('span', { class: 'sdtags' }, this.layerTag(node.layer),
      node.lifecycle ? h('span', { class: `pill lc-${node.lifecycle}` }, node.lifecycle) : null,
      row.status === 'suggested' ? h('span', { class: 'pill' }, S.steps.suggested) : null,
      h('small', { class: 'sdfiles' }, files.length ? S.steps.nodeFiles(files.length) : S.steps.noNodeFiles)),
    h('span', { class: 'sdtitle' }, h('b', null, node.key), ' ', node.title || ''),
    node.summary ? h('span', { class: 'sdsum' }, node.summary) : null,
    h('small', { class: 'sdvia' }, `← ${row.fromKey || row.from} · ${row.edgeType}`,
      row.at ? ` · ${S.steps.atStep} ${stepLabel.get(row.at) || row.at}` : (row.depth === 1 ? ` · ${S.steps.flowLevel}` : '')));
    li.append(head, more);
    if (open) this.fillMore(more, flow, row, rows, node, stepLabel);
    return li;
  }

  // The unfolded part of a row: the whole path from the flow, the Node's files and the open button.
  fillMore(more, flow, row, rows, node, stepLabel) {
    const path = dependentPath(rows, row.nodeId);
    const files = node.files || [];
    clear(more,
      node.summary ? null : h('p', { class: 'note' }, S.steps.noSummary),
      h('div', { class: 'sdpath' }, h('small', null, S.steps.path),
        h('ol', null, h('li', null, h('b', null, flow.key)),
          path.map((r) => h('li', null, h('small', null, `← ${r.edgeType}${r.status === 'suggested' ? ` · ${S.steps.suggested}` : ''}`), ' ',
            h('b', null, (this.nodes[r.nodeId] || {}).key || r.nodeId))))),
      row.at ? h('p', { class: 'sdat' }, h('small', null, S.steps.atStep), ' ', stepLabel.get(row.at) || row.at) : null,
      files.length ? h('div', null, h('small', null, S.steps.files, ` ${files.length}`),
        h('ul', { class: 'sfiles' }, files.map((f) => h('li', null, h('code', null, f.path), ' ', h('small', null, f.relation))))) : null,
      h('div', { class: 'factions' }, h('button', { type: 'button', class: 'primary small', onclick: () => this.openFlow(row.nodeId) }, S.steps.openFlow)));
  }
}
