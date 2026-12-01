// The search box of the top bar: Nodes, registered files, document sections, ChangeSets and the reasons
// of Edges in one grouped listbox (GET /api/search). The server ranks and explains each row with one
// snippet; this module draws the groups, keeps rows that answer an older text from being chosen, opens a
// section's document and Nodes in place (a file opens its own screen, which lists the Nodes bound to it; a
// ChangeSet its screen; an Edge the Node it starts from), and lists the Nodes opened last, per project: the
// ones the page reports with remember() once it has read them (a pick here, a list, another tab, an address).
import { api, latest } from './api.mjs';
import { STATUS_MARK, clear, debounce, edgeStatus, h, layerTextVar, layerVar, localTime } from './dom.mjs';
import { S } from './i18n.mjs';

export const RECENT_KEY = 'inspan:search-recent';
export const RECENT_MAX = 8;
// One list per project: a GUI started later on the same address for another project must not offer
// this project's Nodes. `project` is the project root the server reports; without it the list is the
// page's own and nothing is read or kept.
export const recentKey = (project) => `${RECENT_KEY}:${project}`;
export const PAGE = 20; // rows one "show more" step asks for
const DEBOUNCE_MS = 150;
const LABEL = ['id', 'key', 'title', 'layer', 'type'];
const SECTION_TAB = 'source'; // the details tab a Node opened from under a section row shows

const codePoints = (text) => Array.from(text || '');

// [{text, mark}] pieces of `text` for [start, end) ranges counted in code points, as the server counts.
export function markParts(text, ranges) {
  const chars = codePoints(text);
  const parts = [];
  let at = 0;
  for (const [start, end] of ranges || []) {
    const from = Math.max(at, Math.min(start, chars.length));
    const to = Math.min(end, chars.length);
    if (to <= from) continue;
    if (from > at) parts.push({ text: chars.slice(at, from).join(''), mark: false });
    parts.push({ text: chars.slice(from, to).join(''), mark: true });
    at = to;
  }
  if (at < chars.length) parts.push({ text: chars.slice(at).join(''), mark: false });
  return parts;
}

// The ranges that fall inside [from, from + length) of a text, moved so that part starts at 0:
// a file's name and its folder are two labels cut from one highlighted path.
export function sliceRanges(ranges, from, length) {
  const out = [];
  for (const [start, end] of ranges || []) {
    const a = Math.max(start, from);
    const b = Math.min(end, from + length);
    if (b > a) out.push([a - from, b - from]);
  }
  return out;
}

// The snippet's ranges when the snippet is this label, whole; null when the label has no highlight.
export function labelRanges(row, field, label) {
  const snippet = row && row.snippet;
  return snippet && snippet.field === field && snippet.text === label ? snippet.ranges : null;
}

// Whether the row's snippet is already shown on one of its labels (then no separate snippet line).
export function snippetInPlace(row) {
  const snippet = row.snippet;
  if (!snippet) return true;
  if (row.kind === 'node') return (snippet.field === 'title' && snippet.text === row.title) || (snippet.field === 'key' && snippet.text === row.key);
  if (row.kind === 'file') return (snippet.field === 'path' && snippet.text === row.path) || (snippet.field === 'unit' && (row.units || []).includes(snippet.text));
  if (row.kind === 'change') return (snippet.field === 'id' && snippet.text === row.id) || (snippet.field === 'approvedBy' && snippet.text === row.approvedBy);
  if (row.kind === 'edge') return false; // the reason of an Edge is shown by its snippet alone
  return (snippet.field === 'heading' && snippet.text === row.heading) || (snippet.field === 'path' && snippet.text === row.path);
}

// --- recently opened Nodes (a per-viewer convenience; everything works without storage) -----------
export function recentAdd(list, node, max = RECENT_MAX) {
  if (!node || typeof node.id !== 'string') return list;
  const entry = Object.fromEntries(LABEL.filter((key) => node[key] !== undefined).map((key) => [key, node[key]]));
  return [entry, ...list.filter((item) => item.id !== node.id)].slice(0, max);
}

// The Node a details answer (the `result` of /api/nodes/{id}) shows for `nodeId`, or null when it
// shows something else: a broken record, nothing, or an older Node because this read failed.
// The page passes what it gets to remember(), so only Nodes that really opened are listed.
export function openedNode(result, nodeId) {
  const node = result && !result.broken ? result.node : null;
  return node && typeof nodeId === 'string' && node.id === nodeId && typeof node.title === 'string' ? node : null;
}

export function recentRead(storage, key = RECENT_KEY) {
  try {
    const value = JSON.parse(storage.getItem(key) || '[]');
    if (!Array.isArray(value)) return [];
    return value.filter((item) => item && typeof item.id === 'string' && typeof item.title === 'string').slice(0, RECENT_MAX);
  } catch {
    return [];
  }
}

export function recentWrite(storage, list, key = RECENT_KEY) {
  try {
    storage.setItem(key, JSON.stringify(list));
    return true;
  } catch {
    return false;
  }
}

function browserStorage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

// Rows may be chosen only while they answer what the box holds now. Typing makes them stale at
// once; Enter pressed meanwhile waits for the answer to the current text and applies to that.
export class ResultGuard {
  constructor() {
    this.shown = null; // the request key the drawn rows answer
    this.wanted = null; // the request key of the text in the box
    this.enter = false; // Enter was pressed while the rows were stale
    this.typed = true; // the wanted answer is to text the viewer typed, not to a row of the list ("N more")
    this.failed = null; // the error code that answered the wanted request: nothing is on its way until it is asked again
  }

  get fresh() {
    return this.wanted !== null && this.shown === this.wanted;
  }

  // An answer is awaited: the drawn rows answer something else and the request has not failed.
  get waiting() {
    return !this.fresh && this.failed === null;
  }

  // `typed` false: a row of the list asked ("N more", "all results"). Enter pressed again before that
  // answer is here repeats the key that asked; it is not a choice of the row the answer will bring.
  want(key, { typed = true } = {}) {
    if (key !== this.wanted) this.enter = false; // Enter was meant for the text typed before
    this.wanted = key;
    this.typed = typed;
    this.failed = null; // asked (again)
  }

  // true: act on the active row now. false: nothing to act on yet (remembered when an answer is due).
  pressEnter() {
    if (this.fresh) return true;
    this.enter = this.wanted !== null && this.typed && this.failed === null; // after a failure no answer is due
    return false;
  }

  // The viewer turned away (Esc, the focus left, a Node was chosen): a waiting Enter is dropped.
  cancel() {
    this.enter = false;
  }

  // The drawn rows answer nothing any more (the model was read again): the same text asks again.
  forget() {
    this.shown = null;
    this.enter = false;
  }

  // 'ignore' (an answer to older text), 'show', or 'choose' (show, then apply the waiting Enter).
  arrive(key) {
    if (key !== this.wanted) return 'ignore';
    this.shown = key;
    this.failed = null;
    const choose = this.enter;
    this.enter = false;
    return choose ? 'choose' : 'show';
  }

  // The request for `key` failed with the error `code`. For the wanted text that is the end of the
  // waiting: nothing arrives until it is asked again (want).
  fail(key, code = 'ERROR') {
    if (key !== this.wanted) return;
    this.enter = false;
    this.failed = code || 'ERROR';
  }
}

export const requestKey = (text, kind = null) => `${kind || ''}\n${text}`;

// Whether a section row opens in place: it has Nodes to show, or a document to lead to.
const opens = (row) => row.nodeTotal > 0 || Boolean(row.fileId);

export function headText(group, strings = S) {
  const name = strings.search.kind[group.kind] || group.kind;
  return group.partialTotal ? `${name} ${group.total} · ${strings.search.partial(group.partialTotal)}` : `${name} ${group.total}`;
}

export const rowKey = (row) => `${row.kind}:${row.id}`;

// What the listbox shows, top to bottom. Lines with `item: true` can be moved to and chosen.
// view = {mode: 'recent' | 'all' | 'kind' | 'failed', text, groups, recent, expanded: Set(rowKey)}
export function searchLines(view, strings = S) {
  const lines = [];
  const item = (line) => lines.push({ ...line, item: true });
  if (view.mode === 'failed') { // the request for the text in the box failed: say so and offer to ask again
    lines.push({ type: 'empty', text: strings.search.failed });
    item({ type: 'retry' });
    return lines;
  }
  if (view.mode === 'recent') {
    if (!view.recent.length) return lines;
    lines.push({ type: 'head', group: 'recent', text: strings.search.recent });
    for (const node of view.recent) item({ type: 'node', group: 'recent', node });
    return lines;
  }
  if (view.mode === 'kind') item({ type: 'back' });
  let rows = 0;
  for (const group of view.groups) {
    if (group.error) lines.push({ type: 'note', text: strings.search.sectionsUnavailable(group.error.message) });
    if (!group.available || !group.rows.length) continue;
    rows += group.rows.length;
    lines.push({ type: 'head', group: group.kind, text: headText(group, strings) });
    let divided = false;
    for (const row of group.rows) {
      if (row.partial && !divided) {
        divided = true;
        lines.push({ type: 'divider', group: group.kind, text: strings.search.partialDivider });
      }
      if (['node', 'file', 'change', 'edge'].includes(row.kind)) { // a file, a ChangeSet open their screens, an Edge the Node it starts from
        item({ type: row.kind, group: group.kind, ...(row.kind === 'node' ? { node: row } : {}), row, partial: Boolean(row.partial) });
        continue;
      }
      // A document section opens in place: the way to its document's screen first (when the answer names the
      // document), then the Nodes made from it.
      const open = opens(row) && view.expanded.has(rowKey(row));
      item({ type: 'toggle', group: group.kind, row, open, partial: Boolean(row.partial) });
      if (!open) continue;
      if (row.fileId) item({ type: 'doc', group: group.kind, row, child: true });
      for (const node of row.nodes) item({ type: 'node', group: group.kind, node, child: true, tab: SECTION_TAB });
      if (row.nodeTotal > row.nodes.length) {
        lines.push({ type: 'note', group: group.kind, child: true, text: strings.search.moreNodes[row.kind](row.nodeTotal - row.nodes.length) });
      }
    }
    if (group.more > 0) item({ type: view.mode === 'kind' ? 'page' : 'more', group: group.kind, kind: group.kind, count: group.more });
  }
  if (!rows) lines.push({ type: 'empty', text: strings.search.none(view.text) });
  return lines;
}

// Where a list `view` px high, scrolled to `top`, scrolls to so that the lines from `first` to `last`
// (px from the top of the list's content: an opened row and the end of what is under it) are in
// sight: down just far enough to show `last`, never past `first`, and never up.
export function revealTop(top, view, first, last) {
  return Math.max(top, Math.min(first, last - view));
}

// --- drawing ------------------------------------------------------------------------------------
function marked(text, ranges) {
  return ranges ? markParts(text, ranges).map((part) => (part.mark ? h('mark', null, part.text) : part.text)) : text;
}

function layerPill(layer) {
  return h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, layer);
}

function snippetLine(row) {
  if (snippetInPlace(row)) return null;
  const { field, pointer, text, ranges } = row.snippet;
  return h('span', { class: 'sb-snip' }, h('span', { class: 'sb-field' }, `${S.search.fields[field] || field}${pointer || ''}`), marked(text, ranges));
}

function linkCounts(edges) {
  if (!edges) return null;
  const label = S.search.edges(edges.confirmed, edges.suggested);
  return h('span', { class: 'sb-count', title: label, 'aria-hidden': 'true' }, `●${edges.confirmed}`, edges.suggested ? ` ◌${edges.suggested}` : null);
}

function bindingMarks(bindings) {
  return (bindings || []).map((item) => h('span', { class: `sb-bind ${item.status}`, title: `${item.relation} · ${edgeStatus(item.status).word}` },
    `${STATUS_MARK[item.status] || '?'} ${item.relation}`));
}

function nodeRow(line, attrs) {
  const { node, row } = line;
  const said = [node.layer, node.key, node.title, node.type, row && row.edges ? S.search.edges(row.edges.confirmed, row.edges.suggested) : null,
    ...(node.bindings || []).map((item) => `${item.relation} ${edgeStatus(item.status).word}`),
    line.partial ? S.search.partialDivider : null].filter(Boolean).join(' · ');
  return h('div', { ...attrs, class: `sb-row node${line.child ? ' child' : ''}${line.partial ? ' partial' : ''}`, 'aria-label': said },
    h('span', { class: 'dot', style: { background: layerVar(node.layer) }, 'aria-hidden': 'true' }),
    h('span', { class: 'sb-main' },
      h('span', { class: 'sb-title' }, marked(node.title, row ? labelRanges(row, 'title', row.title) : null)),
      h('span', { class: 'sb-sub' }, h('code', { class: 'sb-key' }, marked(node.key, row ? labelRanges(row, 'key', row.key) : null)), row ? snippetLine(row) : null)),
    h('span', { class: 'sb-meta' }, bindingMarks(node.bindings), layerPill(node.layer), node.type ? h('span', { class: 'sb-type' }, node.type) : null,
      row ? linkCounts(row.edges) : null));
}

// A file: its name and folder, the units that matched, its own state and how many Nodes are bound to it.
// Choosing it opens the file's screen.
function fileRow(line, attrs) {
  const { row } = line;
  const count = row.nodeTotal ? S.search.nodeCount(row.nodeTotal) : S.search.noNode;
  const ranges = labelRanges(row, 'path', row.path);
  const start = codePoints(row.path).length - codePoints(row.name).length;
  const title = marked(row.name, ranges && sliceRanges(ranges, start, codePoints(row.name).length));
  const folder = row.path.slice(0, row.path.length - row.name.length);
  const units = (row.units || []).map((name) => h('code', { class: 'sb-unit' }, marked(name, labelRanges(row, 'unit', name))));
  const sub = [folder ? h('span', { class: 'sb-path' }, marked(folder, ranges && sliceRanges(ranges, 0, start))) : null,
    units.length ? h('span', { class: 'sb-units' }, units, row.unitMatches > units.length ? ` +${row.unitMatches - units.length}` : null) : null,
    row.condition ? h('span', { class: 'pill' }, S.search.condition[row.condition] || row.condition) : null];
  const said = [S.search.kind.file, row.path, count, line.partial ? S.search.partialDivider : null].filter(Boolean).join(' · ');
  return h('div', { ...attrs, class: `sb-row file${line.partial ? ' partial' : ''}`, 'aria-label': said },
    h('span', { class: 'sb-caret', 'aria-hidden': 'true' }, '›'),
    h('span', { class: 'sb-main' }, h('span', { class: 'sb-title' }, title), h('span', { class: 'sb-sub' }, sub, snippetLine(row))),
    h('span', { class: 'sb-meta quiet' }, count));
}

// A document section: its heading and path, and how many Nodes came from it. Choosing it opens them in place.
function toggleRow(line, attrs) {
  const { row, open } = line;
  const count = row.nodeTotal ? S.search.nodeCount(row.nodeTotal) : S.search.noNode;
  const state = opens(row) ? (open ? S.search.expanded : S.search.collapsed) : null;
  const heading = row.heading || (row.wholeFile ? S.src.wholeFile : S.src.preamble);
  const title = marked(heading, labelRanges(row, 'heading', row.heading));
  const sub = [h('span', { class: 'sb-path' }, marked(row.path, labelRanges(row, 'path', row.path)))];
  const said = [S.search.kind[row.kind], `${row.path} ${row.heading}`, count, state,
    line.partial ? S.search.partialDivider : null].filter(Boolean).join(' · ');
  return h('div', { ...attrs, class: `sb-row ${row.kind}${line.partial ? ' partial' : ''}${opens(row) ? '' : ' leaf'}`, 'aria-label': said },
    h('span', { class: 'sb-caret', 'aria-hidden': 'true' }, opens(row) ? (open ? '▾' : '▸') : '·'),
    h('span', { class: 'sb-main' }, h('span', { class: 'sb-title' }, title), h('span', { class: 'sb-sub' }, sub, snippetLine(row))),
    h('span', { class: `sb-meta${row.nodeTotal ? '' : ' quiet'}` }, count));
}

// The way from an opened section to its document's screen (document Focus).
function docRow(line, attrs) {
  const { row } = line;
  return h('div', { ...attrs, class: 'sb-row doc child', 'aria-label': S.search.openDocument(row.path) },
    h('span', { class: 'sb-caret', 'aria-hidden': 'true' }, '›'),
    h('span', { class: 'sb-main' }, h('span', { class: 'sb-title' }, S.search.document), h('span', { class: 'sb-sub' }, h('span', { class: 'sb-path' }, row.path))));
}

// A ChangeSet: its ID, status and time, its trigger and approver, how many operations it has and the Nodes
// it names. Choosing it opens its screen (ChangeSet Focus).
function changeRow(line, attrs) {
  const { row } = line;
  const status = S.focus.other.change.status[row.status] || row.status;
  const time = row.appliedAt || row.createdAt;
  const keys = (row.nodes || []).map((node) => node.key).join(', ');
  const said = [S.search.kind.change, row.id, status, row.approvedBy ? `${S.search.approver} ${row.approvedBy}` : null, S.search.operations(row.operations),
    line.partial ? S.search.partialDivider : null].filter(Boolean).join(' · ');
  return h('div', { ...attrs, class: `sb-row change${line.partial ? ' partial' : ''}`, 'aria-label': said },
    h('span', { class: 'sb-caret', 'aria-hidden': 'true' }, '›'),
    h('span', { class: 'sb-main' }, h('span', { class: 'sb-title' }, h('code', { class: 'sb-key' }, marked(row.id, labelRanges(row, 'id', row.id)))),
      h('span', { class: 'sb-sub' }, [status, time ? localTime(time) : null, `${row.trigger.entity}${row.trigger.targetId ? ` ${row.trigger.targetId}` : ''}`].filter(Boolean).join(' · '),
        row.approvedBy ? [' · ', `${S.search.approver} `, marked(row.approvedBy, labelRanges(row, 'approvedBy', row.approvedBy))] : null, snippetLine(row))),
    h('span', { class: 'sb-meta quiet' }, S.search.operations(row.operations), keys ? ` · ${keys}` : null));
}

// An Edge whose reason matched: the Node it starts from, its type and the Node it leads to (each layer by
// colour), its status by ● or ◌ and in words, and the reason. Choosing it opens the Node it starts from.
function edgeRow(line, attrs) {
  const { row } = line;
  const { mark, word: status } = edgeStatus(row.status);
  const end = (node) => [h('span', { class: 'dot', style: { background: layerVar(node.layer) }, 'aria-hidden': 'true' }), h('code', { class: 'sb-key' }, node.key)];
  const said = [S.search.kind.edge, `${row.from.key} ${row.type} ${row.to.key}`, status, line.partial ? S.search.partialDivider : null].filter(Boolean).join(' · ');
  return h('div', { ...attrs, class: `sb-row edge${line.partial ? ' partial' : ''}`, 'aria-label': said },
    h('span', { class: 'sb-caret', 'aria-hidden': 'true' }, '›'),
    h('span', { class: 'sb-main' }, h('span', { class: 'sb-title' }, end(row.from), ` ${row.type} → `, end(row.to)),
      h('span', { class: 'sb-sub' }, `${row.from.title} → ${row.to.title}`, snippetLine(row))),
    h('span', { class: `sb-meta sb-bind ${row.status}` }, `${mark} ${status}`));
}

function actionRow(line, attrs) {
  const text = line.type === 'back' ? `← ${S.search.back}` : line.type === 'retry' ? S.retry
    : line.type === 'page' ? S.search.loadMore(line.count) : S.search.more(line.count);
  return h('div', { ...attrs, class: `sb-row action ${line.type}` }, h('span', { class: 'sb-action' }, text));
}

export class SearchBox {
  // openNode(node, {tab}) shows a chosen Node (and may move the focus to it): `tab` is the details tab to
  // show (a Node listed under a section shows its source); an Edge opens the Node it starts from this way.
  // openFile(id), openChange(id) and openDocument(id) show the screen of a chosen file, ChangeSet or
  // section's document; showError reports a failed request; request(path, options) is api() and
  // rect(element) the element's box on screen (a test passes its own).
  constructor(input, box, { openNode, openFile = () => {}, openChange = () => {}, openDocument = () => {}, showError = () => {}, onRecent = () => {}, storage = browserStorage(),
    request = api, rect = (el) => el.getBoundingClientRect() }) {
    this.onRecent = onRecent; // () => the list of recent Nodes changed
    this.input = input;
    this.box = box;
    this.openNode = openNode;
    this.openFile = openFile;
    this.openChange = openChange;
    this.openDocument = openDocument;
    this.showError = showError;
    this.storage = storage;
    this.request = request;
    this.rect = rect;
    this.tails = new Map(); // item index of an open section row -> the last line drawn under it
    this.guard = new ResultGuard();
    this.recentKey = null; // set by useProject(); until then nothing is read from or written to storage
    this.dismissed = false; // Esc closed the list: an answer still on its way must not open it again
    this.view = { mode: 'recent', text: '', groups: [], recent: [], expanded: new Set() };
    this.kind = null; // the one kind whose pages are shown ("N more"), or null for every group
    this.all = null; // {key, groups}: the grouped answer to go back to from one kind's page
    this.items = [];
    this.active = -1;
    this.returnTo = null; // where the focus was when "/" brought it here
    this.inUse = false; // the viewer went on in the box (text, a key, the focus back) since the last Node was chosen
    this.run = debounce(() => this.fetch(), DEBOUNCE_MS);
    input.addEventListener('input', () => { this.inUse = true; this.typed(); });
    input.addEventListener('focus', () => { this.inUse = true; this.reopen(); });
    input.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== this.input) this.close(); }, 120));
    input.addEventListener('keydown', (event) => { if (!event.repeat) this.inUse = true; this.keys(event); }); // a held Enter is still the pick
    box.addEventListener('mousedown', (event) => event.preventDefault()); // the box keeps the focus while a row is clicked
    box.addEventListener('click', (event) => {
      const row = event.target.closest('[data-item]');
      if (row && (this.guard.fresh || this.guard.failed !== null)) this.activate(Number(row.dataset.item)); // rows that answer the text, or "try again"
    });
    document.addEventListener('keydown', (event) => this.shortcut(event));
  }

  get text() {
    return this.input.value.trim();
  }

  get open() {
    return !this.box.hidden;
  }

  // "/" anywhere outside a text field brings the focus here.
  shortcut(event) {
    if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return;
    const active = document.activeElement;
    if (active && (active.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName))) return;
    event.preventDefault();
    this.returnTo = active && active !== document.body ? active : null;
    this.input.focus();
    this.input.select();
  }

  // The project this page shows: its own list of recent Nodes, read from storage when the project
  // is first named or changes. The same project named again (every refresh does) keeps the list the
  // page holds, which is all there is when the storage cannot be used.
  useProject(project) {
    const key = typeof project === 'string' && project ? recentKey(project) : null;
    if (key === this.recentKey) return;
    this.recentKey = key;
    this.view.recent = this.storage && this.recentKey ? recentRead(this.storage, this.recentKey) : [];
    this.onRecent();
    if (this.open && this.view.mode === 'recent') this.draw();
  }

  typed() {
    const text = this.text;
    this.dismissed = false;
    this.view.expanded = new Set();
    this.all = null;
    if (!text) {
      latest('search'); // drop a request still on its way
      this.showRecent();
      return;
    }
    this.kind = null;
    this.guard.want(requestKey(text));
    this.stale();
    this.run();
  }

  // Focus came back: recent Nodes for an empty box, otherwise the rows of the text it holds. When
  // nothing answers that text (it was there before any request, or the request failed) it is asked again.
  reopen() {
    this.dismissed = false;
    if (!this.text) return this.showRecent();
    return this.guard.fresh ? this.draw() : this.typed();
  }

  // The page read the model again: rows drawn before answer an older snapshot. They are asked for
  // again at once when the list is open, otherwise the next time the box is used.
  invalidate() {
    this.all = null;
    if (!this.text) return;
    this.guard.forget();
    if (this.open) this.typed();
    else this.stale();
  }

  showRecent() {
    this.kind = null;
    this.view = { ...this.view, mode: 'recent', text: '', groups: [] };
    this.guard.want(requestKey(''));
    this.guard.arrive(requestKey(''));
    this.active = -1;
    this.draw();
  }

  // Dimmed and busy while an answer is awaited; a request that failed is not awaited any more.
  stale() {
    const waiting = this.guard.waiting;
    this.box.classList.toggle('stale', waiting);
    this.box.setAttribute('aria-busy', String(waiting));
  }

  // The request for the text in the box failed. The rows of the older text answer nothing the
  // viewer can act on: the list says that the search failed and offers one row that asks again
  // (Enter or a click). The page asks again by itself when its status returns to OK (retry).
  showFailed() {
    this.kind = null;
    this.all = null;
    this.view = { ...this.view, mode: 'failed', text: this.text, groups: [] };
    this.active = 0;
    this.draw();
  }

  // The error code of a failed request that retry() would ask again now, or null.
  get failure() {
    return this.text && document.activeElement === this.input ? this.guard.failed : null;
  }

  // The server answers again: the failed request is repeated while the box is in use. Without the
  // focus nothing is asked; the box asks when the viewer comes back to it (reopen).
  retry() {
    if (this.failure === null) return false;
    this.typed();
    return true;
  }

  async fetch({ offset = 0 } = {}) {
    const text = this.text;
    const kind = this.kind || null;
    if (!text) return;
    const key = requestKey(text, kind);
    let payload;
    try {
      payload = await this.request('/api/search', { params: { q: text, kind, limit: kind ? PAGE : null, offset: kind ? offset : null }, signal: latest('search') });
    } catch (error) {
      if (error.code === 'ABORTED') return;
      this.guard.fail(key, error.code);
      if (key === this.guard.wanted) this.showFailed();
      this.showError(error);
      return;
    }
    const outcome = this.guard.arrive(key);
    if (outcome === 'ignore') return;
    let groups = payload.result.groups;
    if (kind && offset && this.view.mode === 'kind' && this.view.groups.length) {
      const before = this.view.groups[0];
      groups = groups.map((group) => ({ ...group, rows: [...before.rows, ...group.rows] }));
    } else {
      this.active = kind && groups.some((group) => group.rows.length) ? 1 : 0; // past the "all results" row
    }
    this.view = { ...this.view, mode: kind ? 'kind' : 'all', text, groups };
    if (!kind) this.all = { key, groups };
    this.draw();
    // The waiting Enter is applied only where it was pressed: in this box, with its list still wanted.
    if (outcome === 'choose' && this.open && document.activeElement === this.input) this.activate(this.active);
  }

  draw() {
    const lines = searchLines(this.view);
    this.items = lines.filter((line) => line.item);
    this.active = this.items.length ? Math.max(0, Math.min(this.active, this.items.length - 1)) : -1;
    if (this.view.mode === 'recent') this.active = Math.min(this.active, -1); // recent Nodes are offered, none is preselected
    this.stale();
    if (!lines.length || this.dismissed || document.activeElement !== this.input) return this.close();
    let index = -1;
    const children = [];
    let group = null;
    let owner = -1; // the open section row the lines that follow belong to
    this.tails = new Map();
    for (const line of lines) {
      const attrs = line.item ? { role: 'option', id: `so-${index += 1}`, 'aria-selected': String(index === this.active), dataset: { item: String(index) } } : { role: 'presentation' };
      let el;
      if (line.type === 'head') el = h('div', { class: 'sb-head', id: `sg-${line.group}`, role: 'presentation' }, line.text);
      else if (line.type === 'divider') el = h('div', { class: 'sb-divider', role: 'presentation' }, line.text);
      else if (line.type === 'note') el = h('div', { class: `sb-note${line.child ? ' child' : ''}`, role: 'presentation' }, line.text);
      else if (line.type === 'empty') el = h('div', { class: 'sb-empty', role: 'presentation' }, line.text);
      else if (line.type === 'node') el = nodeRow(line, attrs);
      else if (line.type === 'file') el = fileRow(line, attrs);
      else if (line.type === 'toggle') el = toggleRow(line, attrs);
      else if (line.type === 'doc') el = docRow(line, attrs);
      else if (line.type === 'change') el = changeRow(line, attrs);
      else if (line.type === 'edge') el = edgeRow(line, attrs);
      else el = actionRow(line, attrs);
      if (line.type === 'toggle') owner = index;
      else if (line.child) this.tails.set(owner, el);
      if (!line.group) {
        group = null;
        children.push(h('li', { role: 'presentation', class: 'sb-free' }, el));
        continue;
      }
      if (!group || group.name !== line.group) {
        group = { name: line.group, el: h('li', { class: 'sb-group', role: 'group', 'aria-labelledby': `sg-${line.group}` }) };
        children.push(group.el);
      }
      group.el.append(el);
    }
    clear(this.box, children);
    this.box.hidden = false;
    this.input.setAttribute('aria-expanded', 'true');
    this.mark();
    return undefined;
  }

  // Move the active mark without redrawing.
  mark() {
    for (const el of this.box.querySelectorAll('[role=option]')) el.setAttribute('aria-selected', String(Number(el.dataset.item) === this.active));
    const current = this.active >= 0 ? this.box.querySelector(`#so-${this.active}`) : null;
    if (current && current.scrollIntoView) current.scrollIntoView({ block: 'nearest' });
    this.input.setAttribute('aria-activedescendant', current ? current.id : '');
  }

  // A section row was opened: the list scrolls down just far enough to show the lines under
  // it (its Nodes, and the note that there are more), as many as fit while the row itself stays in
  // sight. The focus and the active row are as they were.
  reveal(index) {
    const row = this.box.querySelector(`#so-${index}`);
    const tail = this.tails.get(index);
    if (!row || !tail) return;
    const top = this.box.scrollTop;
    const edge = this.rect(this.box).top + (this.box.clientTop || 0) - top; // where the list's content starts on screen
    const next = revealTop(top, this.box.clientHeight, this.rect(row).top - edge, this.rect(tail).bottom - edge);
    if (next !== top) this.box.scrollTop = next;
  }

  // The list closes (Esc, the focus left, a Node was chosen): an Enter still waiting for an answer goes with it.
  close() {
    this.guard.cancel();
    this.box.hidden = true;
    this.input.setAttribute('aria-expanded', 'false');
    this.input.setAttribute('aria-activedescendant', '');
  }

  keys(event) {
    if (event.isComposing) return; // an IME is still composing a syllable
    if (event.key === 'Escape') return this.escape(event);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!this.open) return this.reopen();
      if (!this.guard.fresh || !this.items.length) return undefined;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      this.active = this.active < 0 ? (step > 0 ? 0 : this.items.length - 1) : (this.active + step + this.items.length) % this.items.length;
      return this.mark();
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      if (event.repeat) return undefined; // a held key chooses once
      if (!this.text && this.active < 0) return undefined;
      if (this.guard.failed !== null) return this.typed(); // the request failed: Enter asks again
      if (this.dismissed) { // Esc closed the list: Enter brings it back (now, or when its answer arrives) and chooses nothing
        this.dismissed = false;
        return this.guard.fresh ? this.draw() : undefined;
      }
      if (!this.open && this.guard.fresh) return this.draw();
      if (this.guard.pressEnter()) this.activate(Math.max(this.active, 0));
    }
    return undefined;
  }

  // Esc closes the list first, and it stays shut when an answer arrives later; pressed again it clears
  // the text and gives the focus back to where "/" took it from.
  escape(event) {
    if (this.open) {
      event.preventDefault();
      this.dismissed = true;
      return this.close();
    }
    if (this.input.value) {
      event.preventDefault();
      this.input.value = '';
      this.typed();
      this.close();
    }
    const back = this.returnTo;
    this.returnTo = null;
    if (back && back.isConnected && back.getClientRects().length) back.focus();
    return undefined;
  }

  activate(index) {
    const line = this.items[index];
    if (!line) return;
    if (line.type === 'node') {
      this.choose(line.node, line.tab);
    } else if (line.type === 'edge') {
      this.choose(line.row.from); // the Node the Edge starts from, at its connections (the entry of a search pick)
    } else if (['file', 'change', 'doc'].includes(line.type)) { // a screen of its own: the file, the ChangeSet, the section's document
      this.close();
      this.returnTo = null;
      this.inUse = false;
      if (line.type === 'file') this.openFile(line.row.id);
      else if (line.type === 'change') this.openChange(line.row.id);
      else this.openDocument(line.row.fileId);
    } else if (line.type === 'toggle') {
      if (!opens(line.row)) return;
      const key = rowKey(line.row);
      if (!this.view.expanded.delete(key)) this.view.expanded.add(key);
      this.active = index;
      this.draw();
      if (this.view.expanded.has(key)) this.reveal(index);
    } else if (line.type === 'more') {
      this.kind = line.kind;
      this.view.expanded = new Set();
      this.guard.want(requestKey(this.text, this.kind), { typed: false });
      this.stale();
      this.fetch();
    } else if (line.type === 'page') {
      this.active = index;
      this.fetch({ offset: this.view.groups[0].rows.length });
    } else if (line.type === 'retry') {
      this.typed();
    } else if (line.type === 'back') {
      this.kind = null;
      this.view.expanded = new Set();
      this.guard.want(requestKey(this.text), { typed: false });
      if (this.all && this.all.key === this.guard.wanted) {
        this.guard.arrive(this.all.key);
        this.view = { ...this.view, mode: 'all', groups: this.all.groups };
        this.active = 0;
        this.draw();
      } else {
        this.stale();
        this.fetch();
      }
    }
  }

  // The Nodes opened last, newest first (8 at most). The Connections tab's start lists them too: this
  // is the one store of them.
  get recent() {
    return this.view.recent;
  }

  // A Node was opened (chosen here, or anywhere on the page): newest first, kept for the next visit.
  remember(node) {
    this.view.recent = recentAdd(this.view.recent, node);
    this.keep();
  }

  // A listed Node is gone from the model (the page read it and got NOT_FOUND): it is not offered again.
  forget(nodeId) {
    const kept = this.view.recent.filter((item) => item.id !== nodeId);
    if (kept.length === this.view.recent.length) return;
    this.view.recent = kept;
    this.keep();
  }

  keep() {
    if (this.storage && this.recentKey) recentWrite(this.storage, this.view.recent, this.recentKey);
    this.onRecent(); // the list changed: whoever shows it besides this box draws it again
  }

  // The page lists the Node among the recent ones once it has read it (remember); a Node that cannot
  // be read is never put on the list from here.
  // `inUse` starts again here: the page reads it when the Node has been read, to leave the focus in
  // the box if the viewer has gone on there meanwhile.
  choose(node, tab) {
    this.close();
    this.returnTo = null;
    this.inUse = false;
    return this.openNode(node, { tab });
  }
}
