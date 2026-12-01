// Structure: the business as a vertical flowchart, entered flow by flow. The whole model is never drawn: each
// level is one bounded answer of the server (gui/structure.py).
// - #structure: the business flows (L1 workflow, domain_rule, archive_policy) top to bottom, after the flows they
//   follow; an arrow to the next flow (solid: confirmed, dashed: suggested). Each box: its steps, the Nodes
//   resting on it by type, its warnings. Last, the Nodes resting on no flow (GET /api/structure).
// - #structure/flow/<id>: one flow's steps top to bottom; beside each step the Nodes resting on that step, the
//   deeper ones counted on their box; the Nodes resting on the flow as a whole, its sub-flows (L3 user flows),
//   and the flows before and after it (GET /api/structure/flow/{id}).
// - #structure/rests/<flow>[/<box>@<at>]: the list a number of a flow opens: every Node resting on the flow (its
//   Node count), or the deeper Nodes counted on one box (its +N; `at` its station index or `flow`). The server
//   counts and lists the same rows (GET /api/structure/flow/{id}/rests).
// - #structure/unassigned: the Nodes resting on no flow, by layer (GET /api/structure/unassigned).
// - #structure/layers[/<L>[/<type>]]: the Node browser: layers and their types, one layer's types, one type's
//   Nodes (GET /api/structure/layers, /layer/{L}, /area). An old #structure/<L>/... address is replaced by it.
// Any of these with a Node ID at the end: that Node in the side panel (detail.mjs); a Node with steps or states of
// its own shows them as a step chart in the centre (GET /api/structure/node/{id}). Every way to another level is a
// link, so Back walks up again. Nothing moves.
import { api } from './api.mjs';
import { DetailPanel } from './detail.mjs';
import { clear, cliButton, errorBox, h, layerSoftVar, layerTextVar, layerVar } from './dom.mjs';
import { S } from './i18n.mjs';

const LAYERS = ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'];
export const PAGE = 50; // rows a page has at most (gui_structure.PAGE)
const ID = /^[A-Za-z0-9_-]{3,80}$/;
const TYPE = /^[a-z][a-z0-9_]{0,199}$/;
const AT = /^(\d{1,2}|flow)$/; // a group of a flow: a station index, or `flow` for the flow as a whole (gui_structure.WHOLE)

// The parts after #structure ↔ {view, flow, box, at, layer, area, node}. view: 'map' (the flows), 'flow', 'rests',
// 'unassigned', 'layers'. An old address (#structure/<L>/...) is the layer view with `legacy`; any other first part is
// `unknown`. A box of a rests list is one part, `<box>@<at>`: '@' is in no ID, so it is never the Node of the panel.
export function parseStructureRoute(parts) {
  const [first = '', ...rest] = parts || [];
  if (!first) return { view: 'map', node: null };
  if (first === 'flow') return rest[0] ? { view: 'flow', flow: rest[0], node: rest[1] || null } : { view: 'map', node: null };
  if (first === 'rests') {
    if (!rest[0]) return { view: 'map', node: null };
    const at = (rest[1] || '').indexOf('@');
    if (at < 0) return { view: 'rests', flow: rest[0], box: null, at: null, node: rest[1] || null };
    return { view: 'rests', flow: rest[0], box: rest[1].slice(0, at), at: rest[1].slice(at + 1), node: rest[2] || null };
  }
  if (first === 'unassigned') return { view: 'unassigned', node: rest[0] || null };
  if (first === 'layers') {
    const [layer = '', area = '', node = ''] = rest;
    return { view: 'layers', layer: layer || null, area: layer && area ? area : null, node: layer && area && node ? node : null };
  }
  if (/^L\d+$/.test(first)) return { ...parseStructureRoute(['layers', first, ...rest]), legacy: true };
  return { view: 'map', node: null, unknown: true };
}

export function structureRoute(r = {}) {
  if (r.view === 'flow' && r.flow) return ['flow', r.flow, r.node].filter((v) => v).join('/');
  if (r.view === 'rests' && r.flow) return ['rests', r.flow, r.box ? `${r.box}@${r.at}` : null, r.node].filter((v) => v).join('/');
  if (r.view === 'unassigned') return ['unassigned', r.node].filter((v) => v).join('/');
  if (r.view === 'layers') return ['layers', r.layer, r.layer ? r.area : null, r.layer && r.area ? r.node : null].filter((v) => v).join('/');
  return '';
}

// The route of what the centre draws: the address without its Node.
export const levelOf = (r) => structureRoute({ ...r, node: null });

export const isStructureAddress = (hash) => /^#structure(\/|$)/.test(String(hash || ''));
export const structureAddress = (route) => (route ? `#structure/${route}` : '#structure');

const partsOf = (hash) => String(hash || '').replace(/^#/, '').split('/').slice(1).map((part) => {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
});
const routeParts = (route) => (route ? route.split('/') : []);

// The part of an address the server cannot have: 'view' (no such view), 'flow', 'box', 'layer', 'area', 'node', or null.
export function badPart(r) {
  if (r.unknown) return 'view';
  if ((r.view === 'flow' || r.view === 'rests') && !ID.test(r.flow)) return 'flow';
  if (r.view === 'rests' && r.box !== null && r.box !== undefined && !(ID.test(r.box) && AT.test(r.at))) return 'box';
  if (r.layer && !LAYERS.includes(r.layer)) return 'layer';
  if (r.area && !TYPE.test(r.area)) return 'area';
  if (r.node && !ID.test(r.node)) return 'node';
  return null;
}

// What is left of an address when one part of it is not there: the level above that part.
export function above(r, part) {
  if (part === 'node') return { ...r, node: null, legacy: undefined };
  if (part === 'box') return { view: 'flow', flow: r.flow, node: null };
  if (part === 'area') return { view: 'layers', layer: r.layer, node: null };
  if (part === 'layer') return { view: 'layers', node: null };
  return { view: 'map', node: null };
}

// The arrows of a step chart: one into each next station for steps and lists, one per transition between
// stations for a state machine (`from`/`to` are station indexes; a transition naming a state that is not a
// station is left out and counted by `dropped`). `status` is a transition's own (the flow map's suggested arrows).
export function stepArrows(answer) {
  const n = (answer.steps || []).length;
  if (answer.source === 'transitions') {
    return (answer.transitions || []).filter((t) => Number.isInteger(t.from) && Number.isInteger(t.to) && t.from < n && t.to < n)
      .map((t, i) => ({ id: `t${i}`, from: t.from, to: t.to, condition: t.condition ?? null, status: t.status ?? null }));
  }
  return (answer.steps || []).slice(1).map((_, i) => ({ id: `s${i + 1}`, from: i, to: i + 1, condition: null, status: null }));
}

export function dropped(answer) {
  if (answer.source !== 'transitions') return 0;
  return (answer.transitions || []).length - stepArrows(answer).length;
}

export const STATION = { w: 300, h: 44, line: 16, gap: 44, lane: 16 };
export const FLOWBOX = { w: 460, h: 30, line: 18, gap: 40, lane: 16 }; // a flow of the flow map
export const NODEBOX = { w: 210, h: 44, gap: 8, indent: 28 }; // a Node beside a station
export const STEP_FOLD = 8; // a station with more Node boxes than this shows STEP_FOLD - 1 and a box that unfolds the rest

// The groups of a flow answer as drawn: a station whose boxes are more than STEP_FOLD shows the first STEP_FOLD - 1
// and one more box {more: n} that unfolds it; an unfolded station ends with {fold: true}. `open`: the stations unfolded.
export function foldGroups(groups, open = new Set()) {
  return (groups || []).map((g) => {
    if (g.at === null || g.at === undefined || g.boxes.length <= STEP_FOLD) return g;
    if (open.has(g.at)) return { ...g, boxes: [...g.boxes, { fold: true }] };
    return { ...g, boxes: [...g.boxes.slice(0, STEP_FOLD - 1), { more: g.boxes.length - (STEP_FOLD - 1) }] };
  });
}

// A connector that leaves a side level, turns at `out` and comes back level to `x2`: right angles with rounded
// corners (radius 8, less when the two levels are close), never a diagonal or a curve.
export function elbow(x1, y1, out, y2, x2) {
  const r = Math.min(8, Math.abs(y2 - y1) / 2, Math.abs(out - x1), Math.abs(out - x2));
  const h = Math.sign(out - x1) || 1;
  const v = Math.sign(y2 - y1) || 1;
  const back = Math.sign(x2 - out) || -h;
  return `M${x1} ${y1} H${out - h * r} Q${out} ${y1} ${out} ${y1 + v * r} V${y2 - v * r} Q${out} ${y2} ${out + back * r} ${y2} H${x2}`;
}

// Where the stations of a step chart go: one under the other, as wide as fits beside the arcs (`size`: STATION or
// FLOWBOX). An arrow to the next station runs straight down in the gap (side by side when there are several); a
// jump forward or a state that stays runs round the right side, a way back round the left (right-angled `elbow`s), each
// one lane further out than the shorter ones it shares a stretch with. Returns {stations: [{x, y, w, h}], paths: [{id, d, back, side,
// condition, status, label}], width, height, reach}; `label` is where the condition of an arrow down is written (beside
// its line), else null; `reach` is the right edge of the outermost arc.
export function stepLayout(answer, width, lines = () => 0, size = STATION) {
  const steps = answer.steps || [];
  const arrows = stepArrows(answer);
  const level = (side) => {
    const placed = [];
    const out = new Map();
    const items = arrows.filter(side).map((a) => ({ a, lo: Math.min(a.from, a.to), hi: Math.max(a.from, a.to) }))
      .sort((p, q) => (p.hi - p.lo) - (q.hi - q.lo) || p.lo - q.lo);
    for (const item of items) {
      let k = 0;
      while (placed[k] && placed[k].some(([lo, hi]) => item.lo <= hi && lo <= item.hi)) k += 1;
      (placed[k] = placed[k] || []).push([item.lo, item.hi]);
      out.set(item.a.id, k + 1);
    }
    return { levels: placed.length, of: out };
  };
  const right = level((a) => a.to > a.from + 1 || a.to === a.from);
  const left = level((a) => a.to < a.from);
  const full = Math.max(200, Math.floor(width || 600));
  const x = left.levels * size.lane + 8;
  const w = Math.max(140, Math.min(size.w, full - x - right.levels * size.lane - 8));
  const stations = [];
  let y = 0;
  steps.forEach((_, i) => {
    const h = size.h + lines(i) * size.line;
    stations.push({ x, y, w, h });
    y += h + (i < steps.length - 1 ? size.gap : 0);
  });
  const paths = [];
  const nexts = new Map();
  for (const a of arrows) if (a.to === a.from + 1) nexts.set(a.from, [...(nexts.get(a.from) || []), a]);
  for (const [from, group] of nexts) {
    const a = stations[from];
    const b = stations[from + 1];
    group.forEach((arrow, k) => {
      const cx = a.x + a.w / 2 + (k - (group.length - 1) / 2) * 14;
      paths.push({ id: arrow.id, d: `M${cx} ${a.y + a.h} L${cx} ${b.y}`, back: false, side: 'down', condition: arrow.condition, status: arrow.status,
        label: arrow.condition ? { x: cx + 6, y: a.y + a.h + size.gap / 2 + 4 } : null });
    });
  }
  // Each end on a side gets its own attach point: the ends on one side of a station are spread 12px apart around
  // its middle (inner lanes nearer the middle), so two connectors never leave or arrive at the same point.
  const ends = new Map();
  const end = (at, side, arrow, lane) => {
    const key = `${at}:${side}`;
    ends.set(key, [...(ends.get(key) || []), { arrow, lane }]);
  };
  for (const arrow of arrows) {
    if (arrow.to === arrow.from + 1) continue;
    const side = arrow.to < arrow.from ? 'left' : 'right';
    const lane = (side === 'left' ? left : right).of.get(arrow.id);
    end(arrow.from, side, `${arrow.id}:out`, lane);
    end(arrow.to, side, `${arrow.id}:in`, lane);
  }
  const at = new Map();
  for (const [key, list] of ends) {
    const station = stations[Number(key.split(':')[0])];
    const step = Math.min(12, (station.h - 8) / Math.max(1, list.length));
    list.sort((p, q) => p.lane - q.lane || (p.arrow < q.arrow ? -1 : 1))
      .forEach((item, k) => at.set(item.arrow, station.y + station.h / 2 + (k - (list.length - 1) / 2) * step));
  }
  for (const arrow of arrows) {
    if (arrow.to === arrow.from + 1) continue;
    const a = stations[arrow.from];
    const b = stations[arrow.to];
    const y1 = at.get(`${arrow.id}:out`);
    const y2 = at.get(`${arrow.id}:in`);
    if (arrow.to < arrow.from) {
      const out = a.x - left.of.get(arrow.id) * size.lane;
      paths.push({ id: arrow.id, d: elbow(a.x, y1, out, y2, b.x),
        back: true, side: 'left', condition: arrow.condition, status: arrow.status });
    } else {
      const edge = a.x + a.w;
      const out = edge + right.of.get(arrow.id) * size.lane;
      paths.push({ id: arrow.id, d: elbow(edge, y1, out, y2, edge), back: false, side: 'right',
        condition: arrow.condition, status: arrow.status });
    }
  }
  return { stations, paths, width: full, height: y, reach: x + w + right.levels * size.lane };
}

// The flow map as a step chart: the flows of the page are its stations, an arrow from a flow to each flow of the page
// that follows it (its status kept: a suggested one is dashed). A flow that follows from another page has no arrow;
// its box names it.
export function mapArrows(flows) {
  const at = new Map((flows || []).map((f, i) => [f.id, i]));
  return { source: 'transitions', steps: flows || [],
    transitions: (flows || []).flatMap((f, i) => (f.following || []).filter((n) => at.has(n.id)).map((n) => ({ from: i, to: at.get(n.id), status: n.status }))) };
}

// The lines a flow box has beyond its head: title, counts, and its summary and types when it has them.
export function flowLines(flow, page) {
  const away = (flow.following || []).filter((n) => !page.has(n.id)).length;
  return 2 + (flow.summary ? 1 : 0) + ((flow.kinds || []).length ? 1 : 0) + (away ? 1 : 0);
}

// One flow's chart: its stations in a column (STATION boxes, as wide as `width` leaves room for), and right of the
// outermost arc the Node boxes of each station, in rows of as many as fit; a station is as tall as its boxes. A
// connector runs level from the station to each box. Returns {stations, paths, boxes: [{at, k, x, y, w, h}],
// links: [{at, k, d}], width, height}.
export function flowLayout(answer, width, meta = () => 0) {
  const groups = new Map((answer.groups || []).filter((g) => g.at !== null && g.at !== undefined).map((g) => [g.at, g]));
  const full = Math.max(280, Math.floor(width || 720));
  const narrow = full < 560; // a phone: a narrower station column, the boxes closer to it
  const col = narrow ? Math.max(150, Math.floor(full * 0.45)) : Math.max(220, Math.min(340, Math.floor(full * 0.42)));
  const first = stepLayout(answer, col, (i) => meta(i) + (groups.has(i) ? 1 : 0));
  const left = first.reach + (narrow ? 16 : NODEBOX.indent);
  const room = Math.max(120, full - left);
  const w = Math.min(NODEBOX.w, room);
  const cols = Math.max(1, Math.floor((room + NODEBOX.gap) / (w + NODEBOX.gap)));
  const need = (i) => {
    const n = groups.has(i) ? groups.get(i).boxes.length : 0;
    const rows = Math.ceil(n / cols);
    return rows ? rows * NODEBOX.h + (rows - 1) * NODEBOX.gap : 0;
  };
  const lines = (i) => {
    const m = meta(i) + (groups.has(i) ? 1 : 0);
    return m + Math.max(0, Math.ceil((need(i) - STATION.h - m * STATION.line) / STATION.line));
  };
  const laid = stepLayout(answer, col, lines);
  const boxes = [];
  const links = [];
  for (const [at, group] of groups) {
    const station = laid.stations[at];
    if (!station) continue;
    group.boxes.forEach((_, k) => {
      const box = { at, k, x: left + (k % cols) * (w + NODEBOX.gap), y: station.y + Math.floor(k / cols) * (NODEBOX.h + NODEBOX.gap), w, h: NODEBOX.h };
      boxes.push(box);
      const y = box.y + box.h / 2;
      links.push({ at, k, d: `M${station.x + station.w} ${y} H${box.x}` });
    });
  }
  const most = Math.min(cols, Math.max(0, ...[...groups.values()].map((g) => g.boxes.length)));
  return { ...laid, boxes, links, width: Math.max(full, most ? left + most * (w + NODEBOX.gap) - NODEBOX.gap : 0) };
}

const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) if (value !== undefined && value !== null) el.setAttribute(key, String(value));
  for (const child of children) if (child) el.append(child);
  return el;
}

const text = (value) => (typeof value === 'string' ? value : JSON.stringify(value));
const lineClass = (p) => `sv-line${p.back ? ' back' : ''}${p.status === 'suggested' ? ' suggested' : ''}`;
const META = ['actor', 'system', 'result'];

export class StructureScreen {
  // `openNode(id)`: the Node on the Connections screen. `onOpened(id)`: the side panel drew a Node a pick opened.
  constructor(root, { layerNames = {}, openNode = () => {}, onOpened = () => {}, toast = () => {} }) {
    this.root = root;
    this.layerNames = layerNames;
    this.openNode = openNode;
    this.onOpened = onOpened;
    this.toast = toast;
    this.hash = null; // the snapshot of what is drawn; null: read it again when it is shown
    this.shown = null; // the route drawn ('' the flows, 'flow/<id>', 'unassigned', 'layers/...', each with a Node ID or not)
    this.offset = 0; // the page of the level drawn (not in the address)
    this.answer = null; // what the centre draws: {level, route, offset, result, gui, hash}
    this.node = null; // the /api/structure/node answer of the Node in the side panel
    this.turn = 0; // the last load asked for: an older one that ends later draws nothing
    this.refocus = null; // where the keyboard goes after the next draw: 'title', or the ID of a Node's box
    this.loading = null;
    this.stale = false; // the model changed: the side panel reads its Node again when it is drawn next
    this.unfolded = new Map(); // flow ID -> the stations whose Node boxes are all shown (STEP_FOLD)
    this.center = h('div', { class: 'sv-center' });
    this.body = h('div', { class: 'col sv-detail' });
    this.drawer = h('aside', { class: 'sv-drawer', 'aria-label': S.detailLabel, hidden: true },
      h('div', { class: 'drawerhead' }, h('span', { class: 'title' }, S.detailLabel),
        h('button', { type: 'button', class: 'small', title: S.structure.openFocusTitle, onclick: () => { if (this.selected) this.openNode(this.selected); } },
          S.structure.openFocus),
        h('button', { type: 'button', class: 'ghost small', 'aria-label': S.structure.closeDetail, title: S.structure.closeDetail,
          onclick: () => this.closeNode() }, '×')),
      this.body);
    this.drawer.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      this.closeNode();
    });
    this.detail = new DetailPanel(this.body, { onNavigate: (id) => this.openNode(id), toast, idPrefix: 'sv-' });
    clear(root, h('div', { class: 'sv-body' }, this.center, this.drawer));
    this.sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(() => this.relayout()) : null;
    if (this.sizes) this.sizes.observe(this.center);
  }

  // The Node in the side panel, or null.
  get selected() {
    return parseStructureRoute(routeParts(this.shown)).node || null;
  }

  // The route the tab shows; wiring.mjs writes it into the tab button's history entry.
  get route() {
    return this.shown || '';
  }

  // The tab is shown: what the address names when it is one of this tab's, else what was shown last.
  show(force = false) {
    const parts = isStructureAddress(location.hash) ? partsOf(location.hash) : routeParts(this.shown);
    return this.openRoute(parts, { force: force || this.hash === null });
  }

  // Draws what the parts after #structure name. An old layer address is replaced by its new one. A part that cannot
  // be there or that the model does not have is dropped: the nearest level that is there shows, the address is
  // rewritten to match and a notice says what was not found. `page`: a page of the same level (the pager).
  openRoute(parts, { force = false, page = false } = {}) {
    let asked = parseStructureRoute(parts);
    const bad = badPart(asked);
    if (bad) {
      asked = above(asked, bad);
      this.miss(bad, asked);
    } else if (asked.legacy) {
      delete asked.legacy;
      if (isStructureAddress(location.hash)) history.replaceState(null, '', structureAddress(structureRoute(asked)));
    }
    const route = structureRoute(asked);
    if (!force && !page && route === this.shown && this.hash !== null) return this.loading || Promise.resolve();
    if (!page && (force || levelOf(asked) !== levelOf(parseStructureRoute(routeParts(this.shown))))) this.offset = 0;
    const loading = this.load(asked, force || page).finally(() => { if (this.loading === loading) this.loading = null; });
    this.loading = loading;
    return loading;
  }

  // A part of the address that is not there: the address names what is shown (only while it is this tab's).
  miss(part, shown) {
    if (isStructureAddress(location.hash)) history.replaceState(null, '', structureAddress(structureRoute(shown)));
    this.toast(S.structure.routeMiss[part], 'info');
  }

  async load(asked, force) {
    const turn = ++this.turn;
    const level = levelOf(asked);
    const keep = !force && this.answer && this.answer.route === level && this.answer.offset === this.offset;
    this.holdFocus();
    if (!keep) clear(this.center, h('div', { class: 'loading big', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), S.structure.loading));
    let answer = this.answer;
    try {
      if (!keep) answer = await this.read(asked);
    } catch (error) {
      if (turn !== this.turn || error.code === 'ABORTED') return;
      if (error.code === 'NOT_FOUND' && (asked.flow || asked.area)) {
        const part = asked.view === 'rests' && asked.box ? 'box' : asked.flow ? 'flow' : 'area';
        const up = above(asked, part);
        this.miss(part, up);
        this.offset = 0; // the first page of the level above
        return this.load(up, true);
      }
      this.answer = null;
      this.shown = structureRoute(asked);
      this.showNode(null);
      clear(this.center, errorBox(error));
      return;
    }
    let node = null;
    if (asked.node) {
      try {
        node = (await api('/api/structure/node/' + encodeURIComponent(asked.node))).result;
      } catch (error) {
        if (turn !== this.turn || error.code === 'ABORTED') return;
        if (error.code === 'NOT_FOUND') {
          const up = above(asked, 'node');
          this.answer = answer;
          this.miss('node', up);
          return this.load(up, false);
        }
        // A broken record or a failed read: the chart stays, and the side panel says what the Node is.
      }
    }
    if (turn !== this.turn) return;
    this.answer = answer;
    this.node = node;
    this.hash = answer.hash;
    this.shown = structureRoute(asked);
    this.draw();
    this.showNode(asked.node);
  }

  async read(asked) {
    const offset = this.offset || null;
    let level;
    let payload;
    if (asked.view === 'flow') {
      level = 'flow';
      payload = await api('/api/structure/flow/' + encodeURIComponent(asked.flow), { params: { offset } });
    } else if (asked.view === 'rests') {
      level = 'rests';
      payload = await api('/api/structure/flow/' + encodeURIComponent(asked.flow) + '/rests', { params: { at: asked.at, box: asked.box, offset } });
    } else if (asked.view === 'unassigned') {
      level = 'unassigned';
      payload = await api('/api/structure/unassigned', { params: { offset } });
    } else if (asked.view === 'layers' && asked.area) {
      level = 'area';
      payload = await api('/api/structure/area', { params: { layer: asked.layer, area: asked.area, offset } });
    } else if (asked.view === 'layers' && asked.layer) {
      level = 'layer';
      payload = await api('/api/structure/layer/' + encodeURIComponent(asked.layer), { params: { offset } });
    } else if (asked.view === 'layers') {
      level = 'layers';
      payload = await api('/api/structure/layers');
    } else {
      level = 'map';
      payload = await api('/api/structure', { params: { offset } });
    }
    return { level, route: levelOf(asked), offset: this.offset, result: payload.result, gui: payload.gui, hash: payload.gui.snapshotHash };
  }

  // The keyboard was in the tab when a link or a button of it started a draw: it goes to the box of the Node
  // it pressed, or else to the new heading, once the draw is done.
  holdFocus() {
    const el = document.activeElement;
    if (!el || !this.root.contains(el) || this.drawer.contains(el)) return;
    this.refocus = (el.dataset && el.dataset.id) || 'title';
  }

  takeFocus() {
    const where = this.refocus;
    this.refocus = null;
    if (!where || this.root.hidden) return;
    const box = where === 'title' ? null : [...this.center.querySelectorAll('a[data-id]')].find((a) => a.dataset.id === where);
    const target = box || this.center.querySelector('[data-act=title]');
    if (target) target.focus({ preventScroll: true });
  }

  // A link of the screen: another level, at its first page.
  link(route, attrs, ...children) {
    return h('a', { href: structureAddress(route), ...attrs }, ...children);
  }

  layerName(layer) {
    return `${layer} ${this.layerNames[layer] || ''}`.trim();
  }

  // The switch between the flows and the Node browser by layer.
  toggle(view) {
    const layers = view === 'layers';
    return h('nav', { class: 'sv-toggle', 'aria-label': S.structure.toggle },
      this.link('', { 'aria-current': layers ? null : 'page' }, S.structure.flowsTab),
      this.link('layers', { 'aria-current': layers ? 'page' : null }, S.structure.layersTab));
  }

  // The way back up: [{route, label}], the last one where you are.
  crumbs(items) {
    return h('nav', { class: 'sv-crumbs', 'aria-label': S.structure.crumbs }, items.map((item, i) => (i === items.length - 1
      ? h('span', { 'aria-current': 'page' }, item.label)
      : [this.link(item.route, null, item.label), h('span', { class: 'sep', 'aria-hidden': 'true' }, '›')])));
  }

  heading(title, sub) {
    return h('div', { class: 'sv-head' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, title), sub ? h('p', { class: 'sub' }, sub) : null);
  }

  // Draws the centre for the answer of its level, or the step chart of the Node in the side panel.
  draw() {
    const { level, result } = this.answer;
    const asked = parseStructureRoute(routeParts(this.shown));
    const own = this.node && (this.node.steps || []).length && !(level === 'flow' && this.node.node.id === result.flow.id);
    const body = own ? this.drawSteps(this.node, asked)
      : level === 'map' ? this.drawMap(result)
        : level === 'flow' ? this.drawFlow(result, asked)
          : level === 'rests' ? this.drawRests(result, asked)
            : level === 'unassigned' ? this.drawUnassigned(result, asked)
            : level === 'layers' ? this.drawLayers(result)
              : level === 'layer' ? this.drawLayer(result)
                : this.drawArea(result, asked);
    clear(this.center, this.toggle(asked.view), body);
    this.laidWidth = this.width();
    this.takeFocus();
  }

  width() {
    return this.center.clientWidth ? Math.max(160, this.center.clientWidth - 34) : 720; // the centre's padding
  }

  // The page before and after of the level drawn; the address stays.
  pager(offset, shown, total, next) {
    if (!offset && next === null) return null;
    const go = (to) => {
      this.offset = to;
      return this.openRoute(routeParts(this.shown), { page: true });
    };
    return h('div', { class: 'sv-pager' },
      h('button', { type: 'button', disabled: !offset, onclick: () => go(Math.max(0, offset - PAGE)) }, S.structure.prev),
      h('span', { class: 'sv-page' }, S.structure.page(offset + 1, offset + shown, total)),
      h('button', { type: 'button', disabled: next === null, onclick: () => go(next) }, S.structure.next));
  }

  cut(result) {
    return result.cut ? h('p', { class: 'note' }, S.structure.cut) : null;
  }

  // --- the flows ------------------------------------------------------------------------------------
  drawMap(result) {
    const head = this.heading(S.structure.title, S.structure.sub);
    const rest = this.unassignedBox(result.unassigned);
    if (!result.total) {
      return [head, h('div', { class: 'sv-empty' }, h('p', null, result.nodes ? S.structure.noFlows : S.structure.emptyModel),
        h('p', { class: 'note' }, S.structure.noFlowsHint), cliButton(this.answer.gui.cli.change, this.toast),
        h('p', { class: 'sv-list' }, this.link('layers', null, S.structure.toLayers))), result.nodes ? rest : null];
    }
    const flows = result.flows;
    const page = new Set(flows.map((f) => f.id));
    const chart = mapArrows(flows);
    const laid = stepLayout(chart, Math.min(this.width(), FLOWBOX.w + 120), (i) => flowLines(flows[i], page), FLOWBOX);
    const items = flows.map((flow, i) => this.flowBox(flow, laid.stations[i], page));
    return [head, this.cut(result),
      h('div', { class: 'sv-canvas', style: { height: `${laid.height}px` } },
        svg('svg', { class: 'sv-lines', width: laid.width, height: laid.height, viewBox: `0 0 ${laid.width} ${laid.height}`, 'aria-hidden': 'true' },
          arrowHead(), ...laid.paths.map((p) => svg('path', { d: p.d, class: lineClass(p), 'marker-end': 'url(#sv-head)' }))),
        h('ol', { class: 'sv-chart', 'aria-label': S.structure.mapLabel }, items)),
      this.pager(result.offset, flows.length, result.total, result.next),
      h('p', { class: 'note sv-legend' }, S.structure.legend), rest];
  }

  flowBox(flow, box, page) {
    const away = (flow.following || []).filter((n) => !page.has(n.id));
    const marks = [flow.broken ? h('span', { class: 'sv-flag', title: S.structure.brokenFlowTitle(flow.broken) }, S.structure.brokenFlow) : null,
      flow.dropped ? h('span', { class: 'sv-flag', title: S.structure.droppedTitle }, S.structure.droppedMark(flow.dropped)) : null];
    const tip = [`${flow.key} ${flow.title || ''}`, flow.summary, ...(flow.following || []).map((n) => S.structure.followedBy(n.key, n.status))]
      .filter((v) => v).join('\n');
    return h('li', { class: 'sv-flow', style: { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px`, '--c': layerVar('L1'), '--ct': layerTextVar('L1') } },
      this.link(structureRoute({ view: 'flow', flow: flow.id }), { title: tip, 'data-id': flow.id },
        h('span', { class: 'sv-bhead' }, h('b', null, flow.key), h('small', { class: 'sv-type' }, flow.type || ''), marks),
        h('span', { class: 'sv-btitle' }, flow.title || ''),
        flow.summary ? h('span', { class: 'sv-bsum' }, flow.summary) : null,
        h('span', { class: 'sv-counts' }, S.structure.stepCount(flow.steps), ' · ', S.structure.nodes(flow.nodes),
          flow.subflows ? ` · ${S.structure.subflowCount(flow.subflows)}` : ''),
        (flow.kinds || []).length ? h('span', { class: 'sv-kinds' }, flow.kinds.map((k) => h('small', { class: 'sv-kind' }, `${k.type} ${k.n}`)),
          flow.kindsMore ? h('small', { class: 'sv-kind' }, S.structure.kindsMore(flow.kindsMore)) : null) : null,
        away.length ? h('span', { class: 'sv-bsum' }, away.map((n) => `→ ${n.key}${n.status === 'suggested' ? ` (${S.structure.suggested})` : ''}`).join(' ')) : null));
  }

  unassignedBox(n) {
    return h('section', { class: 'sv-rest' }, n
      ? this.link('unassigned', { class: 'sv-unassigned', title: S.structure.unassignedTitle }, S.structure.unassigned(n))
      : h('p', { class: 'note' }, S.structure.allAssigned));
  }

  // --- one flow -------------------------------------------------------------------------------------
  drawFlow(result, asked) {
    const flow = result.flow;
    const route = levelOf(asked);
    const name = `${flow.key} ${flow.title || ''}`.trim();
    // A sub-flow under several lanes: the trail goes through the first, the stubs above name them all.
    const trail = [{ route: '', label: S.structure.title }, ...result.parents.slice(0, 1).map((p) => ({ route: structureRoute({ view: 'flow', flow: p.id }), label: p.key })),
      { route, label: name }];
    const sub = [flow.kind === 'sub' ? S.structure.subflow : flow.type, S.structure.stepCount((result.steps || []).length + result.stepsCut),
      S.structure.nodes(result.nodes)].join(' · ');
    const whole = (result.groups || []).find((g) => g.at === null);
    return [this.crumbs(trail), this.heading(name, sub), flow.summary ? h('p', { class: 'sv-lead' }, flow.summary) : null,
      h('p', { class: 'sv-stepslinks' },
        this.link(structureRoute({ view: 'flow', flow: flow.id, node: flow.id }), { 'data-id': flow.id }, S.structure.flowDetail),
        h('a', { href: `#focus/node/${flow.id}`, class: 'sv-focus', title: S.structure.openFocusTitle }, S.structure.openFocus)),
      this.cut(result),
      this.flowStubs(flow.kind === 'sub' ? result.parents : result.previous, flow.kind === 'sub' ? result.parentsMore || 0 : result.previousMore, 'above',
        flow.kind === 'sub' ? S.structure.parents : S.structure.previous),
      this.flowWarnings(result),
      (result.steps || []).length ? this.drawFlowChart(result, route) : null,
      whole ? this.wholeGroup(whole, route) : null,
      result.subflows.length ? this.flowStubs(result.subflows, result.subflowsMore, 'subs', S.structure.subflows) : null,
      flow.kind === 'sub' ? null : this.flowStubs(result.following, result.followingMore, 'below', S.structure.following),
      this.pager(result.offset, (result.groups || []).reduce((n, g) => n + g.boxes.length, 0), result.total, result.next),
      result.nodes ? h('p', { class: 'sv-list' }, this.link(structureRoute({ view: 'rests', flow: flow.id }), null, S.structure.listFlow)) : null];
  }

  flowWarnings(result) {
    return [result.broken ? h('p', { class: 'note sv-warn' }, S.structure.brokenSteps(result.broken.code)) : null,
      result.source === 'list' ? h('p', { class: 'note' }, S.structure.guess(result.listKey || '')) : null,
      result.dropped ? h('p', { class: 'note sv-warn' }, S.structure.dropped(result.dropped)) : null,
      result.stepsCut ? h('p', { class: 'note' }, S.structure.stepsCut(result.stepsCut)) : null,
      result.transitionsCut ? h('p', { class: 'note' }, S.structure.transitionsCut(result.transitionsCut)) : null,
      !(result.steps || []).length && !result.broken ? h('div', { class: 'sv-empty' }, h('p', null, S.structure.noSteps),
        h('p', { class: 'note' }, S.structure.addSteps), cliButton(this.answer.gui.cli.change, this.toast)) : null];
  }

  // The flows before or after a flow, its lanes (a sub-flow) or its sub-flows: each a link to that flow.
  flowStubs(items, more, side, label) {
    const arrow = side === 'above' ? '↑ ' : side === 'below' ? '↓ ' : '';
    return h('section', { class: `sv-stubs ${side}`, 'aria-label': label }, h('h4', null, `${arrow}${label}`),
      items.length ? h('ul', null, items.map((item) => h('li', { class: item.status === 'suggested' ? 'suggested' : null },
        this.link(structureRoute({ view: 'flow', flow: item.id }), { class: 'sv-stub', title: item.status === 'suggested' ? S.structure.suggestedTitle : null },
          h('b', null, item.key), h('span', { class: 'sv-cname' }, item.title || ''),
          item.steps !== undefined ? h('small', null, S.structure.stepCount(item.steps)) : null,
          item.status === 'suggested' ? h('small', null, S.structure.suggested) : null))),
      more ? h('li', { class: 'note' }, S.structure.stubsMore(more)) : null) : h('p', { class: 'note' }, S.structure.none));
  }

  // A Node resting on the flow: its box opens it in the side panel; `+n` lists what rests on it, `▸` enters a sub-flow.
  // `at`: the station index of its group, null for the flow as a whole.
  nodeBox(box, route, on, place, at = null) {
    const tip = [`${box.key} ${box.title || ''}`, `${box.layer} · ${box.type} · ${box.edgeType}${box.status === 'suggested' ? ` · ${S.structure.suggested}` : ''}`,
      box.below ? S.structure.belowTitle(box.below) : null].filter((v) => v).join('\n');
    return h('li', { class: `sv-node${box.status === 'suggested' ? ' suggested' : ''}${on ? ' on' : ''}`,
      style: { ...(place ? { left: `${place.x}px`, top: `${place.y}px`, width: `${place.w}px`, height: `${place.h}px` } : {}),
        '--c': layerVar(box.layer), '--ct': layerTextVar(box.layer) } },
    this.link(structureRoute({ ...parseStructureRoute(routeParts(route)), node: box.id }), { title: tip, 'data-id': box.id, 'aria-current': on ? 'true' : null },
      h('span', { class: 'sv-bhead' }, h('small', { class: 'sv-tag' }, box.layer), h('b', null, box.key),
        box.steps && !box.sub ? h('span', { class: 'sv-mark', title: S.structure.stepsMarkTitle }, S.structure.stepsMark) : null),
      h('span', { class: 'sv-btitle' }, box.title || '')),
    box.below ? this.link(structureRoute({ view: 'rests', flow: parseStructureRoute(routeParts(route)).flow, box: box.id, at: at === null ? 'flow' : String(at) }),
      { class: 'sv-below', title: S.structure.belowTitle(box.below) }, `+${box.below}`) : null,
    box.sub ? this.link(structureRoute({ view: 'flow', flow: box.id }), { class: 'sv-enter', title: S.structure.enterTitle }, S.structure.enter) : null);
  }

  drawFlowChart(answer, route) {
    const flowId = answer.flow.id;
    const open = this.unfolded.get(flowId) || new Set();
    const result = { ...answer, groups: foldGroups(answer.groups, open) };
    const steps = result.steps;
    const arrows = stepArrows(result);
    const groups = new Map((result.groups || []).filter((g) => g.at !== null).map((g) => [g.at, g]));
    const meta = (i) => META.filter((k) => steps[i][k]).length;
    const laid = flowLayout(result, this.width(), meta);
    const unfold = (at, on) => {
      const set = new Set(open);
      if (on) set.add(at); else set.delete(at);
      this.unfolded.set(flowId, set);
      this.draw();
    };
    const label = (i) => steps[i].label || S.structure.step(i + 1);
    const selected = this.selected;
    const items = steps.map((step, i) => {
      const box = laid.stations[i];
      const group = groups.get(i);
      const tip = [label(i), ...META.filter((k) => step[k]).map((k) => `${S.structure.meta[k]}: ${step[k]}`),
        ...arrows.filter((a) => a.from === i).map((a) => `${S.structure.goesTo(label(a.to))}${a.condition ? ` (${text(a.condition)})` : ''}`)].join('\n');
      return h('li', { class: 'sv-station', title: tip, style: { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px`,
        '--c': layerVar(result.flow.layer || 'L1') } },
      h('span', { class: 'sv-sn' }, String(i + 1)), h('b', null, label(i)),
      META.filter((k) => step[k]).map((k) => h('small', { class: 'sv-sm' }, h('i', null, S.structure.meta[k]), ' ', step[k])),
      group ? h('small', { class: 'sv-sm sv-at' }, S.structure.atStep(group.count, group.deeper)) : null);
    });
    const boxes = laid.boxes.map((place) => {
      const box = groups.get(place.at).boxes[place.k];
      if (box.more || box.fold) return this.foldBox(place, box, () => unfold(place.at, Boolean(box.more)));
      return this.nodeBox(box, route, box.id === selected, place, place.at);
    });
    return h('div', { class: 'sv-canvas sv-flowchart', style: { height: `${laid.height}px`, width: `${laid.width}px` } },
      svg('svg', { class: 'sv-lines', width: laid.width, height: laid.height, viewBox: `0 0 ${laid.width} ${laid.height}`, 'aria-hidden': 'true' },
        arrowHead(),
        ...laid.paths.map((p) => svg('path', { d: p.d, class: lineClass(p), 'marker-end': 'url(#sv-head)' },
          p.condition ? svg('title', null, document.createTextNode(text(p.condition))) : null)),
        ...laid.paths.filter((p) => p.side === 'down' && p.condition && p.label).map((p) => svg('text', { class: 'sv-cond', x: p.label.x, y: p.label.y },
          document.createTextNode(text(p.condition)))),
        ...laid.links.filter((l) => { const b = groups.get(l.at).boxes[l.k]; return !b.more && !b.fold; })
          .map((l) => svg('path', { d: l.d, class: `sv-tie${groups.get(l.at).boxes[l.k].status === 'suggested' ? ' suggested' : ''}` }))),
      h('ol', { class: 'sv-chart', 'aria-label': S.structure.stepsOf(result.flow.key) }, items),
      h('ul', { class: 'sv-chart sv-nodes', 'aria-label': S.structure.atSteps }, boxes));
  }

  // The box that unfolds a station's other Node boxes ({more: n}) or folds them again ({fold: true}).
  foldBox(place, box, onclick) {
    return h('li', { class: 'sv-node sv-fold', style: { left: `${place.x}px`, top: `${place.y}px`, width: `${place.w}px`, height: `${place.h}px` } },
      h('button', { type: 'button', class: 'link', 'aria-expanded': box.more ? 'false' : 'true', onclick },
        box.more ? S.structure.moreAtStep(box.more) : S.structure.foldStep));
  }

  // The Nodes resting on the flow as a whole (no watchPath points at one of its steps).
  wholeGroup(group, route) {
    const selected = this.selected;
    return h('section', { class: 'sv-whole', 'aria-label': S.structure.whole },
      h('h4', null, S.structure.whole, ' ', h('small', null, S.structure.atStep(group.count, group.deeper))),
      group.boxes.length ? h('ul', { class: 'sv-nodelist' }, group.boxes.map((box) => this.nodeBox(box, route, box.id === selected)))
        : h('p', { class: 'note' }, S.structure.otherPage));
  }

  // --- the list a number of a flow opens ---------------------------------------------------------------
  drawRests(result, asked) {
    const flow = result.flow;
    const route = levelOf(asked);
    const title = result.box ? S.structure.restsOnBox(result.box.key, flow.key) : S.structure.restsOnFlow(flow.key);
    return [this.crumbs([{ route: '', label: S.structure.title }, { route: structureRoute({ view: 'flow', flow: flow.id }), label: flow.key },
      { route, label: result.box ? result.box.key : S.structure.restsHead }]),
    this.heading(title, S.structure.restsSub(result.total)), this.cut(result),
    this.rowList(result.rows, route, asked.node),
    this.pager(result.offset, result.rows.length, result.total, result.next)];
  }

  // --- the Nodes on no flow ---------------------------------------------------------------------------
  drawUnassigned(result, asked) {
    return [this.crumbs([{ route: '', label: S.structure.title }, { route: 'unassigned', label: S.structure.unassignedHead }]),
      this.heading(S.structure.unassignedHead, S.structure.unassignedSub(result.total)), this.cut(result),
      this.rowList(result.rows, 'unassigned', asked.node, true),
      this.pager(result.offset, result.rows.length, result.total, result.next)];
  }

  // Nodes as a list of links (`byLayer`: under a head for each layer), each opening the Node in the side panel.
  rowList(rows, route, selected, byLayer = false) {
    if (!rows.length) return h('p', { class: 'note sv-none' }, S.structure.emptyPage);
    const item = (row) => h('li', { class: row.id === selected ? 'on' : null, style: { '--c': layerVar(row.layer), '--ct': layerTextVar(row.layer) } },
      this.link(`${route}/${row.id}`, { 'data-id': row.id, 'aria-current': row.id === selected ? 'true' : null, title: `${row.key} ${row.title || ''}` },
        h('b', null, row.key), h('span', { class: 'sv-btitle' }, row.title || ''),
        byLayer ? h('small', { class: 'sv-type' }, row.type) : null,
        row.steps ? h('span', { class: 'sv-mark', title: S.structure.stepsMarkTitle }, S.structure.stepsMark) : null,
        row.fromKey ? h('small', { class: 'sv-type' }, S.structure.restsVia(row.fromKey, row.edgeType, row.status)) : null,
        row.summary ? h('small', { class: 'sv-bsum' }, row.summary) : null));
    if (!byLayer) return h('ul', { class: 'sv-rows' }, rows.map(item));
    const layers = [...new Set(rows.map((row) => row.layer))];
    return layers.map((layer) => h('section', { class: 'sv-group', style: { '--ct': layerTextVar(layer) } }, h('h4', null, this.layerName(layer)),
      h('ul', { class: 'sv-rows' }, rows.filter((row) => row.layer === layer).map(item))));
  }

  // --- the Node browser by layer ------------------------------------------------------------------------
  drawLayers(result) {
    const total = result.layers.reduce((sum, layer) => sum + layer.count + layer.broken, 0);
    const head = this.heading(S.structure.layersTitle, S.structure.layersSub);
    if (!total) {
      return [head, h('div', { class: 'sv-empty' }, h('p', null, S.structure.emptyModel), h('p', { class: 'note' }, S.structure.emptyHint),
        cliButton(this.answer.gui.cli.types, this.toast))];
    }
    // Nodes only, by layer and type: what rests on what is the flows' to show, not this list's.
    return [head, this.cut(result), h('ol', { class: 'sv-layers', 'aria-label': S.structure.layersLabel },
      result.layers.map((layer) => this.drawLayerBox(layer)))];
  }

  drawLayerBox(layer) {
    const route = `layers/${layer.layer}`;
    return h('li', { class: 'sv-layer', style: { '--c': layerVar(layer.layer), '--ct': layerTextVar(layer.layer), '--cs': layerSoftVar(layer.layer) } },
      h('div', { class: 'sv-lhead' },
        layer.areaCount ? this.link(route, { class: 'sv-lname', title: S.structure.moreTitle }, this.layerName(layer.layer))
          : h('span', { class: 'sv-lname' }, this.layerName(layer.layer)),
        h('span', { class: 'sv-count' }, S.structure.nodes(layer.count), ' · ', S.structure.types(layer.areaCount)),
        layer.broken ? h('span', { class: 'sv-broken', title: S.structure.brokenTitle }, S.structure.broken(layer.broken)) : null),
      layer.areas.length ? h('div', { class: 'sv-chips' },
        layer.areas.map((chip) => this.chip(layer.layer, chip)),
        layer.more ? this.link(route, { class: 'sv-more', title: S.structure.moreTitle }, S.structure.more(layer.more)) : null)
        : h('p', { class: 'note sv-none' }, S.structure.emptyLayer));
  }

  chip(layer, chip) {
    return this.link(`layers/${layer}/${chip.area}`, { class: 'sv-chip', title: S.structure.typeTitle(chip.area) },
      h('span', { class: 'sv-cname' }, chip.area), h('b', null, String(chip.count)));
  }

  layerTrail(layer, area) {
    return [{ route: 'layers', label: S.structure.layersTitle }, ...(layer ? [{ route: `layers/${layer}`, label: this.layerName(layer) }] : []),
      ...(area ? [{ route: `layers/${layer}/${area}`, label: area }] : [])];
  }

  drawLayer(result) {
    return [this.crumbs(this.layerTrail(result.layer)),
      this.heading(this.layerName(result.layer), `${S.structure.nodes(result.count)} · ${S.structure.types(result.total)}`), this.cut(result),
      result.areas.length ? h('ul', { class: 'sv-arealist' }, result.areas.map((chip) => h('li', null, this.chip(result.layer, chip))))
        : h('p', { class: 'note sv-none' }, S.structure.emptyLayer),
      this.pager(result.offset, result.areas.length, result.total, result.next),
      result.count ? h('p', { class: 'sv-list' }, h('a', { href: `#find/nodes?row=${result.layer}` }, S.structure.listLayer)) : null];
  }

  drawArea(result, asked) {
    return [this.crumbs(this.layerTrail(result.layer, result.area)),
      this.heading(result.area, `${this.layerName(result.layer)} · ${S.structure.nodes(result.total)}`), this.cut(result),
      this.rowList(result.rows, levelOf(asked), asked.node),
      this.pager(result.offset, result.rows.length, result.total, result.next),
      h('p', { class: 'sv-list' }, h('a', { href: `#find/nodes?row=${result.layer}` }, S.structure.listLayer))];
  }

  // The chart is laid out for the width it has; a new width lays it out again from the same answer.
  relayout() {
    if (!this.answer || this.root.hidden || this.width() === this.laidWidth) return;
    this.holdFocus();
    this.draw();
  }

  // --- one Node's steps ------------------------------------------------------------------
  drawSteps(node, asked) {
    const steps = node.steps;
    const arrows = stepArrows(node);
    const outs = (i) => arrows.filter((a) => a.from === i && a.to !== i + 1);
    const meta = (step) => META.filter((k) => step[k]);
    const laid = stepLayout(node, this.width(), (i) => meta(steps[i]).length + Math.min(outs(i).length, 3) + (outs(i).length > 3 ? 1 : 0));
    const label = (i) => steps[i].label || S.structure.step(i + 1);
    const items = steps.map((step, i) => {
      const box = laid.stations[i];
      const more = outs(i);
      const tip = [label(i), ...meta(step).map((k) => `${S.structure.meta[k]}: ${step[k]}`),
        ...arrows.filter((a) => a.from === i).map((a) => `${S.structure.goesTo(label(a.to))}${a.condition ? ` (${text(a.condition)})` : ''}`)].join('\n');
      return h('li', { class: 'sv-station', title: tip, style: { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px`,
        '--c': layerVar(node.node.layer) } },
      h('span', { class: 'sv-sn' }, String(i + 1)), h('b', null, label(i)),
      meta(step).map((k) => h('small', { class: 'sv-sm' }, h('i', null, S.structure.meta[k]), ' ', step[k])),
      more.slice(0, 3).map((a) => h('small', { class: 'sv-go' }, S.structure.goesTo(label(a.to)), a.condition ? ` · ${text(a.condition)}` : '')),
      more.length > 3 ? h('small', { class: 'sv-go' }, S.structure.moreMoves(more.length - 3)) : null);
    });
    const gone = dropped(node);
    const back = levelOf(asked);
    return h('section', { class: 'sv-steps', 'aria-label': S.structure.stepsOf(node.node.key) },
      this.heading(`${node.node.key} ${node.node.title}`, [S.structure.stepsOf(node.node.key), S.structure.source[node.source] || node.source].join(' · ')),
      h('p', { class: 'sv-stepslinks' },
        this.link(back, { class: 'sv-back' }, S.structure.back),
        node.flow ? this.link(structureRoute({ view: 'flow', flow: node.node.id }), { class: 'sv-enter' }, S.structure.enterFlow) : null,
        h('a', { href: `#focus/node/${node.node.id}`, class: 'sv-focus', title: S.structure.openFocusTitle }, S.structure.openFocus)),
      node.source === 'list' ? h('p', { class: 'note' }, S.structure.guess(node.listKey || '')) : null,
      gone ? h('p', { class: 'note sv-warn' }, S.structure.dropped(gone)) : null,
      node.stepsCut ? h('p', { class: 'note' }, S.structure.stepsCut(node.stepsCut)) : null,
      node.transitionsCut ? h('p', { class: 'note' }, S.structure.transitionsCut(node.transitionsCut)) : null,
      h('div', { class: 'sv-canvas', style: { height: `${laid.height}px` } },
        svg('svg', { class: 'sv-lines', width: laid.width, height: laid.height, viewBox: `0 0 ${laid.width} ${laid.height}`, 'aria-hidden': 'true' },
          arrowHead(),
          ...laid.paths.map((p) => svg('path', { d: p.d, class: lineClass(p), 'marker-end': 'url(#sv-head)' },
            p.condition ? svg('title', null, document.createTextNode(text(p.condition))) : null)),
          ...laid.paths.filter((p) => p.side === 'down' && p.condition && p.label).map((p) => svg('text', { class: 'sv-cond', x: p.label.x, y: p.label.y },
            document.createTextNode(text(p.condition))))),
        h('ol', { class: 'sv-chart', 'aria-label': S.structure.stepsOf(node.node.key) }, items)));
  }

  // --- the side panel ------------------------------------------------------------------
  showNode(nodeId) {
    this.drawer.hidden = !nodeId;
    if (!nodeId) {
      if (this.detail.nodeId) this.detail.empty();
      return;
    }
    const opening = this.detail.nodeId !== nodeId;
    if (opening || this.stale) this.detail.show(nodeId).then(() => { if (opening) this.onOpened(nodeId); });
    this.stale = false;
  }

  // Closes the side panel: the level without a Node, as a new history entry; the keyboard goes to the Node's box.
  closeNode() {
    const asked = parseStructureRoute(routeParts(this.shown));
    if (!asked.node) return;
    const route = levelOf(asked);
    history.pushState(null, '', structureAddress(route));
    this.refocus = asked.node;
    return this.openRoute(routeParts(route));
  }

  // "Model changed": everything is read again when the tab is shown next (app.mjs shows it again when it is open).
  reset() {
    this.hash = null;
    this.answer = null;
    this.stale = true; // the Node in the side panel is read again too
    this.detail.reset();
  }
}

// The arrowhead the connectors of a chart end in.
function arrowHead() {
  return svg('defs', null, svg('marker', { id: 'sv-head', viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
    svg('path', { d: 'M0 0 L8 4 L0 8 z', class: 'sv-headmark' })));
}
