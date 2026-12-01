// The whole model in numbers, and the list behind every number, on the Connections tab.
//
// Home (HomeScreen) is what that tab shows without a target, under its search button: the matrix of
// layers (8 rows by 12 columns, 96 cells) and 7 launchers, drawn from GET /api/home. A list (FindScreen)
// is what a number opens: at most 50 rows a page, drawn from GET /api/find, under an address of its own
// (#find/<kind>?<arguments>).
//
// Both show the server's numbers, order and words for commands and count nothing themselves. Status is
// told by a symbol (a number alone or ● confirmed, ◌ suggested only, — none), by the pattern of a bar's
// part and by words for assistive technology, never by colour: colour is the layer. Code is named by
// path and unit name only.
//
// An address is read part by part against the fixed lists below (the contract's `values`); what does not
// fit is "no such list", and no request is ever made from text that was not checked.
//
// Under Home's numbers the page may stand one more card (the `card` of HomeScreen, open-items.mjs): Home draws
// its element and asks it to read after each answer of its own.
import { api, latest } from './api.mjs';
import { relevance } from './detail.mjs';
import { clear, cliButton, edgeStatus, errorBox, h, layerTextVar, layerVar, localTime, restartButton, short } from './dom.mjs';
import { BINDINGS, GLOBS, LIFECYCLE_MARK, SECTION_MARK, SECTION_STATES, STATUS_MARK, approvalWords, breakWords, browserTrail, fileAddress, focusAddress, otherAddress,
  wayNames } from './focus.mjs';
import { S } from './i18n.mjs';

export const PAGE = 50; // rows of one page: the page always asks for this many
export const CELLS = 96; // 8 rows by 12 columns
export const LAUNCHERS = 7;
export const OFFSET_MAX = 1000000000;
export { BINDINGS, GLOBS }; // bindings a file row shows (the rest is said as +N), and the globs it names (focus.mjs)
export const SCROLL_MS = 200; // a list's scroll is written into its history entry this long after it came to rest
const LAYERS = ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'];
const CODE = ['implements', 'verifies', 'follows', 'deviates', 'consumes'];
// The fixed lists an address is held to: the contract's (tests/home-contract.json `values`, for the lists of
// the reach and the narrowing of the workflows tests/lens-contract.json, and for the lists of the ledger and
// the history tests/source-contract.json), name for name.
export const VALUES = {
  kinds: ['nodes', 'features', 'rules', 'files', 'gaps', 'workflows', 'suggested', 'broken', 'ids', 'reach', 'documents', 'batches', 'questions', 'changes'],
  rows: [...LAYERS, 'broken'],
  columns: [...LAYERS, ...CODE],
  layers: LAYERS,
  codeRelations: CODE,
  marks: ['confirmed', 'suggested', 'none'],
  expectations: ['implements', 'verifies'], // the columns that can have a `none` number
  codes: ['confirmed', 'unconfirmed'],
  ruleJudgements: ['deviates'],
  fileJudgements: ['follows', 'deviates', 'mixed', 'linked', 'unjudged', 'outside'],
  gaps: ['isolated', 'suggested_only', 'missing', 'disputed'],
  items: ['badRuns', 'noTests', 'noRun', 'runsUnchecked', 'noCode', 'isolated', 'disputed', 'quality', 'findings', 'withoutSchema', 'document', 'change'],
  itemArguments: { document: { required: ['file'], optional: ['row'] }, change: { required: ['change'], optional: [] } },
  dirs: ['down', 'up'], // the directions of a reach
  reachMarks: ['confirmed', 'suggested', 'files', 'breaks'], // what a number of a ladder counts
  breaks: ['some', 'none'], // the workflows whose downward reach has a break, or has none
  batchStates: ['reflected', 'not_applied', 'unlinked', 'withdrawn', 'reverted', 'status_planned', 'status_awaiting_approval', 'status_approved', 'status_applying',
    'status_failed', 'status_conflicted', 'status_reverted'], // the states of an input batch, as the ledger's status names them
  blocking: ['true', 'false'], // the recorded questions that block, or block nothing
  every: ['true'], // every document (not only those with an open section), every history entry (not only the ChangeSet records)
};
// The arguments of each kind in the order an address writes them (the contract's).
export const KIND_ARGS = { nodes: ['row', 'col', 'mark'], features: ['code'], rules: ['judgement'], files: ['rule', 'judgement'], gaps: ['gap'], workflows: ['breaks'],
  suggested: ['row', 'col'], broken: [], ids: ['item', 'file', 'row', 'change'], reach: ['node', 'dir', 'layer', 'mark'], documents: ['every'], batches: ['state', 'document'],
  questions: ['blocking', 'batch', 'document'], changes: ['every', 'node'] };
const NODE_ID = /^[A-Za-z0-9_-]{3,80}$/; // the server's ID pattern (a Node, a ChangeSet, an input batch)
const FILE_ID = /^[A-Za-z0-9_.-]{3,80}$/; // a file of the source map: a document of the ledger's index (it may end in .N)
const LEDGER_KINDS = ['documents', 'batches', 'questions']; // the lists of the ledger: without one they have no rows and say why
const SOURCE_KINDS = [...LEDGER_KINDS, 'changes']; // the lists of source-contract.json: their head says whether the ledger is there
const UNIT = { documents: 'documents', batches: 'batches', questions: 'questions' }; // what the total of a list of the ledger counts (changes: below)
const MARK_SIGN = { confirmed: '', suggested: STATUS_MARK.suggested, none: '—' }; // a cell writes `15 · ◌7 · —5`
const BAR_SIGN = { confirmed: STATUS_MARK.confirmed, suggested: STATUS_MARK.suggested, none: '—' };
const BAR_PATTERN = { confirmed: 'solid', suggested: 'dotted', none: 'open', rest: 'hatch' }; // a bar's parts are told apart by pattern
const ROW_MARK = { suggestedOnly: STATUS_MARK.suggested, isolated: '—', missing: '△' };
// The entry a Node row of a list opens its Node with (wiring.mjs defaultLens gives the lens): a rule of the
// list of rules at its scope, a workflow at its reach down; a Node of any other list is a link.
const ENTRY = { rules: 'rules', workflows: 'workflows' };
const COVERAGE = [['inScope', null], ['follows', 'follows'], ['deviates', 'deviates'], ['mixed', 'mixed'], ['linked', 'linked'], ['unjudged', 'unjudged'],
  ['boundOutsideScope', 'outside']]; // the numbers of a rule that have a list of files, with the judgement that list takes
const GONE = ['NOT_FOUND', 'BROKEN_RECORD', 'UNKNOWN_CHANGESET']; // what a list is about is not there: no retry helps

// --- addresses (pure) ---------------------------------------------------------------------------------
export const isFindAddress = (hash) => /^#find(\/|\?|$)/.test(String(hash || ''));

function allowed(kind, name, value) {
  if (name === 'row' || name === 'layer') return VALUES.layers.includes(value);
  if (name === 'col') return VALUES.columns.includes(value);
  if (name === 'mark') return (kind === 'reach' ? VALUES.reachMarks : VALUES.marks).includes(value);
  if (name === 'dir') return VALUES.dirs.includes(value);
  if (name === 'breaks') return VALUES.breaks.includes(value);
  if (name === 'node' || name === 'batch') return NODE_ID.test(value);
  if (name === 'every') return VALUES.every.includes(value);
  if (name === 'state') return VALUES.batchStates.includes(value);
  if (name === 'blocking') return VALUES.blocking.includes(value);
  if (name === 'document') return FILE_ID.test(value);
  if (name === 'code') return VALUES.codes.includes(value);
  if (name === 'judgement') return (kind === 'rules' ? VALUES.ruleJudgements : VALUES.fileJudgements).includes(value);
  if (name === 'gap') return VALUES.gaps.includes(value);
  if (name === 'item') return VALUES.items.includes(value);
  if (name === 'file') return FILE_ID.test(value);
  return (name === 'rule' || name === 'change') && NODE_ID.test(value);
}

// The list a query names, with every part checked: {kind, <the arguments given>, offset}, or null when
// it names none. An argument is a text of its fixed list (or an ID of the server's pattern), the
// arguments are ones the kind takes together, and the offset is a whole multiple of the page.
export function findQuery(given) {
  if (!given || typeof given !== 'object' || !VALUES.kinds.includes(given.kind)) return null;
  const { kind } = given;
  const names = KIND_ARGS[kind];
  const has = (name) => given[name] !== undefined && given[name] !== null;
  if (Object.keys(given).some((key) => key !== 'kind' && key !== 'offset' && has(key) && !names.includes(key))) return null;
  const query = { kind };
  for (const name of names.filter(has)) {
    if (typeof given[name] !== 'string' || !allowed(kind, name, given[name])) return null;
    query[name] = given[name];
  }
  if (kind === 'nodes') {
    if ((query.col || query.mark) && !query.row) return null;
    if (query.col && !query.mark) return null;
    if (query.col && query.mark === 'none' && !VALUES.expectations.includes(query.col)) return null; // no cell of that column has the number
  }
  if (kind === 'suggested' && query.col && !query.row) return null;
  if (kind === 'files' && !query.rule) return null;
  if (kind === 'reach' && (!query.node || !query.dir)) return null;
  if (kind === 'changes' && query.every && query.node) return null; // the list of a Node holds every entry that names it already
  if (kind === 'ids') {
    if (!query.item) return null;
    const own = VALUES.itemArguments[query.item] || { required: [], optional: [] };
    if (['file', 'row', 'change'].some((name) => query[name] && ![...own.required, ...own.optional].includes(name))) return null;
    if (own.required.some((name) => !query[name])) return null;
  }
  const offset = has('offset') ? given.offset : 0;
  if (!Number.isInteger(offset) || offset < 0 || offset > OFFSET_MAX || offset % PAGE) return null;
  return { ...query, offset };
}

// The address of a list: #find/<kind>, then its arguments in the contract's order, then the offset of a
// later page. `limit` is never in an address.
export function findAddress(query) {
  const parts = KIND_ARGS[query.kind].filter((name) => query[name] !== undefined && query[name] !== null).map((name) => `${name}=${query[name]}`);
  if (query.offset) parts.push(`offset=${query.offset}`);
  return `#find/${query.kind}${parts.length ? `?${parts.join('&')}` : ''}`;
}

// The list an address names, or null ("no such list"). Every part is read as the text it is: nothing is
// decoded, a name is given once, and a value is one of its list.
export function parseFindAddress(hash) {
  const found = /^#find\/([a-z]+)(?:\?(.*))?$/.exec(String(hash || ''));
  if (!found) return null;
  const given = Object.create(null);
  given.kind = found[1];
  for (const pair of found[2] === undefined ? [] : found[2].split('&')) {
    const at = pair.indexOf('=');
    const name = at < 0 ? pair : pair.slice(0, at);
    const value = at < 0 ? '' : pair.slice(at + 1);
    if (!name || !value || name in given) return null;
    if (name !== 'offset') given[name] = value;
    else if (/^(0|[1-9][0-9]{0,9})$/.test(value)) given.offset = Number(value);
    else return null;
  }
  return findQuery(given);
}

// What the page asks the server for: the list's arguments, the offset of a later page, and 50 rows.
export function requestOf(query) {
  const { offset, ...asked } = query;
  return { ...asked, ...(offset ? { offset } : {}), limit: PAGE };
}

// The name a list has before its answer is here (the server's `head.title` says the same, and a test holds the two together).
export function titleOfQuery(query) {
  const { kind } = query;
  if (kind === 'nodes') return query.col ? 'nodes.cell' : query.mark ? 'nodes.bar' : query.row ? 'nodes.layer' : 'nodes.all';
  if (kind === 'suggested') return query.col ? 'suggested.cell' : query.row ? 'suggested.layer' : 'suggested.all';
  if (kind === 'features') return `features.${query.code || 'all'}`;
  if (kind === 'rules' || kind === 'files') return `${kind}.${query.judgement || 'all'}`;
  if (kind === 'gaps') return `gaps.${query.gap || 'all'}`;
  if (kind === 'ids') return `ids.${query.item}`;
  if (kind === 'workflows') return `workflows.${query.breaks || 'all'}`;
  if (kind === 'reach') return `reach.${query.dir}.${query.mark || 'all'}`;
  if (kind === 'documents') return query.every ? 'documents.every' : 'documents.open';
  if (kind === 'batches') return `batches.${['state', 'document'].filter((name) => query[name]).join('.') || 'all'}`;
  if (kind === 'questions') {
    const parts = [query.blocking ? (query.blocking === 'true' ? 'blocking' : 'nonblocking') : null, query.batch ? 'batch' : null, query.document ? 'document' : null];
    return `questions.${parts.filter(Boolean).join('.') || 'all'}`;
  }
  if (kind === 'changes') return query.node ? 'changes.node' : query.every ? 'changes.every' : 'changes.records';
  return `${kind}.all`;
}

// The scroll a history entry keeps for the list it names, or 0.
export function scrollOfState(state) {
  const kept = state && typeof state === 'object' && state.find && typeof state.find === 'object' ? state.find.scroll : 0;
  return Number.isFinite(kept) && kept > 0 ? kept : 0;
}

// --- what an answer says (pure; no number is made here) -------------------------------------------------
// The matrix as it is drawn: at most 8 rows of at most 12 cells, each cell the one the answer holds at
// that place (row by row). An answer that carried more is not drawn further.
export function matrixRows(matrix) {
  const columns = matrix.columns.slice(0, VALUES.columns.length);
  return matrix.rows.slice(0, VALUES.rows.length).map((row, at) => ({ row, cells: columns.map((_, col) => matrix.cells[at * matrix.columns.length + col]).filter(Boolean) }));
}

// The numbers of a cell that are counted there, in the order they are written. A number that is null is
// not counted (nothing is drawn for it); 0 is a count.
export function cellNumbers(cell) {
  return VALUES.marks.filter((mark) => cell[mark] !== null).map((mark) => ({ mark, n: cell[mark] }));
}

// Where an arrow key goes in the matrix. `grid` is its rows, each a list of slots (the row's head, then
// its cells), each slot the names of the numbers that can be pressed there. Left and Right walk the
// numbers of a row; Up and Down go to the nearest row that has a number in the same slot; Home and End go
// to the ends of the row, with Ctrl to the ends of the matrix. null: there is nowhere to go.
export function matrixStep(grid, name, key, ctrl = false) {
  const r = grid.findIndex((row) => row.some((slot) => slot.includes(name)));
  if (r < 0) return null;
  const line = grid[r].flat();
  const at = line.indexOf(name);
  if (key === 'ArrowRight') return line[at + 1] || null;
  if (key === 'ArrowLeft') return at > 0 ? line[at - 1] : null;
  const all = grid.flat(2);
  if (key === 'Home') return (ctrl ? all : line)[0];
  if (key === 'End') return ctrl ? all[all.length - 1] : line[line.length - 1];
  if (key !== 'ArrowUp' && key !== 'ArrowDown') return null;
  const s = grid[r].findIndex((slot) => slot.includes(name));
  const i = grid[r][s].indexOf(name);
  const step = key === 'ArrowUp' ? -1 : 1;
  for (let next = r + step; next >= 0 && next < grid.length; next += step) {
    const slot = grid[next][s];
    if (slot && slot.length) return slot[Math.min(i, slot.length - 1)];
  }
  return null;
}

// The rows of a page that are drawn (50 at most) and where they stand in the list.
export function pageRange(page) {
  const rows = page.rows.slice(0, PAGE);
  return { rows, from: rows.length ? page.offset + 1 : 0, to: rows.length ? page.offset + rows.length : 0, total: page.total,
    past: !rows.length && page.total > 0 }; // an offset past the end: no row here, but the list has rows
}

// Where the pager goes from a page: the offsets of the first, the previous and the next page, null where there is none.
export function pagerOf(page) {
  return { first: page.offset > 0 ? 0 : null, prev: page.offset > 0 ? Math.max(0, page.offset - PAGE) : null, next: page.offset + PAGE < page.total ? page.offset + PAGE : null };
}

// The choices a list offers: the values of the one argument of its kind that has a fixed list, each with
// the list it opens. None for a kind without such an argument, and for the Nodes of a bar or a cell.
export function choicesOf(query) {
  const { kind } = query;
  const one = (name, values, keep = {}) => ({ name, choices: [null, ...values].map((value) => ({ value, on: (query[name] || null) === value,
    query: { kind, ...keep, ...(value ? { [name]: value } : {}) } })) });
  if (kind === 'features') return one('code', ['unconfirmed', 'confirmed']);
  if (kind === 'gaps') return one('gap', VALUES.gaps);
  if (kind === 'rules') return one('judgement', VALUES.ruleJudgements);
  if (kind === 'files') return one('judgement', VALUES.fileJudgements, { rule: query.rule });
  if (kind === 'nodes' && !query.col && !query.mark) return one('row', VALUES.layers);
  if (kind === 'workflows') return one('breaks', VALUES.breaks);
  if (kind === 'reach') return one('mark', VALUES.reachMarks, { node: query.node, dir: query.dir, ...(query.layer ? { layer: query.layer } : {}) });
  const kept = (...names) => Object.fromEntries(names.filter((name) => query[name]).map((name) => [name, query[name]]));
  if (kind === 'documents') return one('every', VALUES.every);
  if (kind === 'batches') return one('state', VALUES.batchStates, kept('document'));
  if (kind === 'questions') return one('blocking', VALUES.blocking, kept('batch', 'document'));
  if (kind === 'changes' && !query.node) return one('every', VALUES.every);
  return null;
}

// The keyboard is nowhere, or on a control that is hidden with its screen (the number that was pressed
// on another screen of the tab): the screen that opens may take it.
const adrift = () => {
  const el = document.activeElement;
  return !el || el === document.body || Boolean(el.closest && el.closest('[hidden]'));
};
const layerPill = (layer) => h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, layer);
const counts = (confirmed, suggested) => [h('span', { class: 'fl-n', 'aria-hidden': 'true' }, `${STATUS_MARK.confirmed}${confirmed} ${STATUS_MARK.suggested}${suggested}`),
  h('span', { class: 'sr-only' }, S.focus.counts(confirmed, suggested))];
const statusMark = (status) => {
  const { mark, word, spoken } = edgeStatus(status);
  return [h('span', { class: 'fl-st', 'aria-hidden': 'true' }, mark), h('span', { class: spoken ? 'sr-only' : 'fl-stw' }, `${spoken ? '' : ' '}${word} `)];
};

// --- Home ---------------------------------------------------------------------------------------------
export class HomeScreen {
  // request: api(). within: the element the start of the Connections screen is drawn in (Home is on
  // screen while its box stands in it). isOpen(): whether that screen is the one on screen now.
  // layerNames(): the names of the layers. openList(query): the list a number opens (FindScreen.open).
  // openReview(address): the Review tab at that address. onFailure(error): the read failed.
  // onSnapshot(hash): the snapshot of the model an answer that was taken was made from (the page lights
  // "model changed" when it is not the one it stands on). card: an element() and read() pair (open-items.mjs)
  // drawn under the numbers and read after each answer of Home (none: Home draws no card).
  constructor({ request = api, within = null, isOpen = () => true, layerNames = () => ({}), openList = () => {}, openReview = () => {},
    onFailure = () => {}, onSnapshot = () => {}, card = null } = {}) {
    Object.assign(this, { request, within, isOpen, layerNames, openList, openReview, onFailure, onSnapshot, card });
    this.state = 'idle'; // 'idle' (never read) | 'reading' | 'shown' | 'failed'
    this.answer = null;
    this.error = null;
    this.asking = null; // the read that is on its way: an answer of any other read is dropped
    this.stale = false; // the model was read again while Home was not on screen: it is read when it is shown
    this.checking = false; // a drawing of the start asked whether Home is to be read: answered after that drawing
    this.grid = []; // the numbers of the matrix that can be pressed, row by row and slot by slot (matrixStep)
    this.at = null; // the number of the matrix the Tab key stops on
    this.want = null; // where the keyboard goes with the next drawing
    this.first = new Promise((resolve) => { this.firstHere = resolve; }); // settles when the first read has its answer, or failed
    this.live = h('p', { class: 'sr-only hm-live', role: 'status' });
    this.body = h('div', { class: 'hm-body' });
    this.box = h('section', { class: 'hm', 'aria-labelledby': 'hm-title' }, h('h4', { id: 'hm-title', tabindex: '-1', 'data-act': 'hm-title' }, S.find.home.title), this.live, this.body,
      this.card ? this.card.element() : null);
    this.body.addEventListener('keydown', (event) => this.keys(event));
    this.draw();
  }

  // What the start of the Connections screen places under its search button. It is asked for with every
  // drawing of the start: a Home that was never read, or that the model was read again under, is read
  // once the page has done what it was doing, and only if the start is still what the screen shows then
  // (an address of a Node draws the start for an instant on its way to the Node: nothing is read for that).
  element() {
    if (this.due && !this.checking) {
      this.checking = true;
      queueMicrotask(() => {
        this.checking = false;
        if (this.due && this.onScreen) this.read();
      });
    }
    return this.box;
  }

  // Home has nothing to show for the model as it is now, and no read is on its way.
  get due() {
    return (this.state === 'idle' || this.stale) && !this.asking;
  }

  get onScreen() {
    return this.isOpen() && (!this.within || this.within.contains(this.box));
  }

  has(el) {
    return Boolean(el) && this.box.contains(el);
  }

  say(words) {
    this.live.textContent = words;
  }

  // The page read the model again ("model changed", a retry after a failure): Home is read again when it
  // is on screen, else when it is shown next. An answer of the reading before is dropped.
  reload() {
    this.asking = null;
    if (this.onScreen) return this.read();
    if (this.state !== 'idle') this.stale = true;
    return undefined;
  }

  async read() {
    const token = {};
    this.asking = token;
    this.stale = false;
    this.answer = null; // the numbers of the model before are not shown as the ones of now
    this.error = null;
    this.state = 'reading';
    this.draw();
    this.say(S.find.home.reading);
    let payload;
    try {
      payload = await this.request('/api/home', { signal: latest('home') });
    } catch (error) {
      if (this.asking !== token) return; // the model was read again meanwhile: a late answer never acts
      this.asking = null;
      this.state = error.code === 'ABORTED' ? 'idle' : 'failed';
      this.error = error;
      this.draw();
      this.firstHere();
      if (this.state !== 'failed') return;
      this.say(S.find.home.failedLead);
      this.onFailure(error);
      return;
    }
    if (this.asking !== token) return;
    this.asking = null;
    this.answer = payload;
    this.state = 'shown';
    this.draw();
    this.say(S.find.home.shown);
    this.firstHere();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
    if (this.card) this.card.read(); // after the numbers: the card of the same model
  }

  retry() {
    if (this.has(document.activeElement)) this.want = { act: 'hm-title' }; // [Try again] goes with its error box
    this.read();
  }

  // --- keys: the matrix is one stop of the Tab key, and the arrows move inside it -----------------------
  keys(event) {
    const el = event.target;
    if (event.defaultPrevented || !el || !el.dataset || el.dataset.act !== 'hm-num' || event.altKey || event.metaKey || event.shiftKey) return false;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key) || (event.ctrlKey && !['Home', 'End'].includes(event.key))) return false;
    event.preventDefault(); // the key is the matrix's: the page does not scroll under it
    const next = matrixStep(this.grid, el.dataset.at, event.key, Boolean(event.ctrlKey));
    if (next) this.rove(next, true);
    return true;
  }

  // The number named `name` becomes the one stop of the Tab key in the matrix (and takes the keyboard).
  // Where the matrix scrolls sideways in its box, the number that took the keyboard is brought whole into
  // view there: clear of the row heads that stay in view (the box's scroll-padding, app.css .hm-scroll) and
  // of the box's edge. The focus alone leaves a number that is partly in view where it is.
  rove(name, focus = false) {
    this.at = name;
    let found = null;
    for (const el of this.body.querySelectorAll('[data-act=hm-num]')) {
      const here = el.dataset.at === name;
      el.setAttribute('tabindex', here ? '0' : '-1');
      if (here) found = el;
    }
    if (!focus || !found) return;
    found.focus({ preventScroll: true });
    found.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  // --- drawing ------------------------------------------------------------------------------------------
  held() {
    const el = document.activeElement;
    return el && el !== document.body && this.has(el) ? { act: el.dataset.act || null, at: el.dataset.at || null } : null;
  }

  find({ act, at = null }) {
    return act ? [...this.box.querySelectorAll(`[data-act=${act}]`)].find((el) => at === null || el.dataset.at === at) || null : null;
  }

  draw() {
    const held = this.held();
    const want = this.want;
    this.want = null;
    this.grid = [];
    clear(this.body, this.state === 'shown' ? this.shown() : this.state === 'failed' ? this.failed() : this.state === 'reading' ? this.reading() : null);
    this.box.setAttribute('aria-busy', String(this.state === 'reading'));
    const names = this.grid.flat(2);
    if (names.length) this.rove(names.includes(this.at) ? this.at : names[0]);
    const asked = want || held;
    if (!asked || (!want && !adrift())) return; // the keyboard is elsewhere, or still where it was
    const next = this.find(asked) || this.find({ act: 'hm-title' });
    if (next) next.focus();
  }

  reading() {
    return h('p', { class: 'hm-reading note' }, S.find.home.reading);
  }

  failed() {
    return [h('p', { class: 'hm-lead' }, S.find.home.failedLead), errorBox(this.error),
      h('button', { type: 'button', class: 'retry', 'data-act': 'hm-retry', onclick: () => this.retry() }, S.retry)];
  }

  // A count of the matrix. Above 0 it is a button that opens its list, named by row, column and what is
  // counted; 0 is plain text (the one rule for 0 on the whole page), and so is a count that has no list.
  number(slot, { at, n, text = String(n), name, query = null, cls = '' }) {
    if (!n || !query) return h('span', { class: `hm-n zero ${cls}`.trim(), title: name }, h('span', { 'aria-hidden': 'true' }, text), h('span', { class: 'sr-only' }, name));
    slot.push(at);
    return h('button', { type: 'button', class: `link hm-n ${cls}`.trim(), title: name, 'aria-label': name, tabindex: '-1', 'data-act': 'hm-num', 'data-at': at,
      onclick: () => { this.rove(at); this.openList(query); } }, text);
  }

  shown() {
    const H = S.find.home;
    const { matrix, launchers } = this.answer.result;
    const names = this.layerNames();
    const columns = matrix.columns.slice(0, VALUES.columns.length);
    const layerColumns = columns.filter((col) => VALUES.layers.includes(col)).length;
    const colName = (col) => (VALUES.layers.includes(col) ? col : S.focus.relation[col] || col);
    const head = h('thead', null,
      h('tr', null, h('th', { class: 'hm-corner', scope: 'col', rowspan: '2' }, H.corner),
        // The name of a group of columns stands in an element of its own: where the table is wider than its
        // box the name stays in view beside the row heads for as long as its columns are (app.css .hm-gname).
        layerColumns ? h('th', { class: 'hm-colgroup', scope: 'colgroup', colspan: String(layerColumns) }, h('span', { class: 'hm-gname' }, H.groupLayers)) : null,
        columns.length > layerColumns ? h('th', { class: 'hm-colgroup', scope: 'colgroup', colspan: String(columns.length - layerColumns) }, h('span', { class: 'hm-gname' }, H.groupCode)) : null),
      h('tr', null, columns.map((col) => h('th', { class: 'hm-col', scope: 'col', title: VALUES.layers.includes(col) ? S.focus.group.layer(col, names[col] || '') : null },
        VALUES.layers.includes(col) ? layerPill(col) : colName(col)))));
    const body = h('tbody', null, matrixRows(matrix).map(({ row, cells }) => this.row(row, cells, colName)));
    const expects = matrix.expects;
    return [
      h('p', { class: 'hm-lead note' }, H.lead),
      h('div', { class: 'hm-scroll', role: 'group', 'aria-label': H.matrix }, h('table', { class: 'hm-matrix' }, h('caption', { class: 'sr-only' }, H.caption), head, body)),
      h('p', { class: 'hm-legend note' }, H.legend, ' ', H.expects(expects.implements.join(', '), expects.verifies.join(', ')), ' ',
        matrix.excludedTypes.length ? H.excluded(matrix.excludedTypes.join(', ')) : null, ' ', H.keys),
      matrix.unreadableFiles > 0 ? h('p', { class: 'hm-unread note' }, H.unreadable(matrix.unreadableFiles)) : null,
      this.launchers(launchers.slice(0, LAUNCHERS)),
    ];
  }

  // One row of the matrix: its head (the layer, its Nodes, the bar of four numbers) and its cells. The
  // row of broken records has its count and neutral cells.
  row(row, cells, colName) {
    const H = S.find.home;
    const slots = [[]];
    const names = this.layerNames();
    let head;
    if (row.key === 'broken') {
      head = h('th', { class: 'hm-rowhead', scope: 'row' }, h('div', { class: 'hm-rowname' }, h('span', { class: 'hm-lname' }, H.broken),
        this.number(slots[0], { at: 'broken/head/records', n: row.records, name: H.brokenName(row.records), query: { kind: 'broken' }, cls: 'hm-count' })));
    } else {
      const part = (mark) => this.number(slots[0], { at: `${row.key}/bar/${mark}`, n: row.bar[mark], text: `${BAR_SIGN[mark]}${row.bar[mark]}`,
        name: H.barName(row.key, row.bar[mark], H.barMark[mark]), query: { kind: 'nodes', row: row.key, mark } });
      head = h('th', { class: 'hm-rowhead', scope: 'row' },
        h('div', { class: 'hm-rowname' }, layerPill(row.key), h('span', { class: 'hm-lname', title: names[row.key] || null }, names[row.key] || ''),
          this.number(slots[0], { at: `${row.key}/head/nodes`, n: row.nodes, name: H.rowName(row.key, row.nodes), query: { kind: 'nodes', row: row.key }, cls: 'hm-count' })),
        h('div', { class: 'hm-bar', 'aria-hidden': 'true' }, ['confirmed', 'suggested', 'none', 'rest'].map((name) => (row.bar[name] > 0
          ? h('span', { class: `hm-seg ${BAR_PATTERN[name]}`, style: { '--n': String(row.bar[name]) } }) : null))),
        h('div', { class: 'hm-barnums' }, part('confirmed'), ' ', part('suggested'), ' ', part('none'), ' ',
          h('span', { class: `hm-n hm-rest${row.bar.rest ? '' : ' zero'}`, title: H.restTitle }, h('span', { 'aria-hidden': 'true' }, H.rest(row.bar.rest)),
            h('span', { class: 'sr-only' }, H.restName(row.key, row.bar.rest)))));
    }
    const tds = cells.map((cell) => {
      const slot = [];
      slots.push(slot);
      const numbers = cellNumbers(cell).map(({ mark, n }, at) => [at ? h('span', { class: 'hm-sep', 'aria-hidden': 'true' }, ' · ') : null,
        this.number(slot, { at: `${cell.row}/${cell.col}/${mark}`, n, text: `${MARK_SIGN[mark]}${n}`, name: H.cellName(cell.row, colName(cell.col), n, H.cellMark[mark]),
          query: { kind: 'nodes', row: cell.row, col: cell.col, mark } })]);
      const review = cell.review ? this.review(slot, cell) : null;
      return h('td', { class: numbers.length ? 'hm-cell' : 'hm-cell neutral', 'data-col': colName(cell.col) }, numbers.length ? h('span', { class: 'hm-nums' }, numbers) : null, review);
    });
    this.grid.push(slots);
    return h('tr', { class: 'hm-row', style: row.key === 'broken' ? null : { '--lc': layerVar(row.key) } }, head, tds);
  }

  // The review entry of a layer cell: K suggested Edges of the queue (the cell's numbers are Nodes), in the Review tab.
  review(slot, cell) {
    const H = S.find.home;
    const at = `${cell.row}/${cell.col}/review`;
    const name = H.reviewName(cell.row, cell.col, cell.review.suggested, cell.review.related);
    slot.push(at);
    return h('button', { type: 'button', class: 'small hm-review', title: name, 'aria-label': name, tabindex: '-1', 'data-act': 'hm-num', 'data-at': at,
      onclick: () => { this.rove(at); this.openReview(cell.review.address); } }, H.review(cell.review.suggested));
  }

  // The launchers: each with its words and its number (`12 / 27` when the answer gives the whole), in the
  // answer's order. A number opens its list (the documents with an open section and the ChangeSet
  // records too); one the server could not count says why.
  launchers(launchers) {
    const L = S.find.launch;
    // A list gets the arguments the answer has, and no other; what names no list of the page (findQuery) is text.
    const number = (n, opens, at, name) => (n && opens && findQuery({ ...opens })
      ? h('button', { type: 'button', class: 'link hm-ln', title: name, 'aria-label': name, 'data-act': 'hm-launch', 'data-at': at, onclick: () => this.openList({ ...opens }) }, String(n))
      : h('span', { class: `hm-ln${n ? '' : ' zero'}`, title: name }, h('span', { 'aria-hidden': 'true' }, String(n)), h('span', { class: 'sr-only' }, name)));
    return h('section', { class: 'hm-launchers', 'aria-labelledby': 'hm-launch-title' }, h('h4', { id: 'hm-launch-title' }, L.title),
      h('ul', { class: 'hm-launch-list' }, launchers.map((entry) => {
        const name = L.name[entry.key] || entry.key;
        return h('li', { class: 'hm-launch', 'data-key': entry.key },
          h('span', { class: 'hm-lwords' }, h('span', { class: 'hm-lname' }, name), L.hint[entry.key] ? h('span', { class: 'hm-lhint note' }, L.hint[entry.key]) : null),
          entry.number === null ? h('span', { class: 'hm-unknown note' }, L.unknown[entry.unknown] || L.unknownOther)
            : h('span', { class: 'hm-lnums' }, number(entry.number, entry.opens, entry.key, L.numberName(name, entry.number)),
              entry.of !== null ? [h('span', { class: 'hm-sep', 'aria-hidden': 'true' }, ' / '),
                number(entry.of, entry.ofOpens, `${entry.key}/of`, L.numberName(L.whole[entry.key] || name, entry.of))] : null));
      })));
  }
}

// --- the lists ----------------------------------------------------------------------------------------
export class FindScreen {
  // root: the element the screen draws in. request: api(). nav: the address and the history state
  // (focus.mjs browserTrail). isOpen(): whether this screen is the one on screen now. layerNames(): the
  // names of the layers. openHome(): the start of the Connections tab. openNode(id, entry): that Node on
  // the Connections screen, with a new path, opened by `entry` (`link`, `workflows` for a row of the
  // workflows list, `rules` for a row of the list of rules: the page's defaultLens gives the lens).
  // openAddress(hash): an address of the page (a Node at the lens it names, #focus/node/<id>/<dir> or
  // #focus/rule/<id>; a file, #focus/file/<id>; a document, an input batch or a ChangeSet,
  // #focus/doc|batch|change/<id>). openBroken(path): that broken record in the details.
  // openReview(address, names): the Review tab at that address (`names`: focus.mjs wayNames of the Nodes a
  // break's entry names). onFailure(error): a read failed.
  // onSnapshot(hash): the snapshot of the model an answer that was taken was made from (as for Home).
  // toast(words): a short message (a command was copied). later(fn): runs fn once the scroll came to rest.
  constructor(root, { request = api, nav = browserTrail(), isOpen = () => true, layerNames = () => ({}), openHome = () => {}, openNode = () => {}, openBroken = () => {},
    openAddress = () => {}, openReview = () => {}, onFailure = () => {}, onSnapshot = () => {}, toast = () => {}, later = (fn) => setTimeout(fn, SCROLL_MS) } = {}) {
    Object.assign(this, { root, request, nav, isOpen, layerNames, openHome, openNode, openBroken, openAddress, openReview, onFailure, onSnapshot, toast, later });
    this.state = 'none'; // 'none' (no such list) | 'reading' | 'shown' | 'gone' (what the list is about is not there) | 'failed'
    this.query = null; // the list that is shown or asked for: {kind, <arguments>, offset}
    this.hash = '#find'; // its address (the address as it was given, for one that names no list)
    this.page = null; // the answer's result, when it is shown
    this.error = null;
    this.asking = null; // the read that is on its way: an answer of any other read is dropped
    this.stale = false; // the model was read again while another screen was open: the list is read when this one is shown
    this.restore = 0; // where the rows scroll to once they are drawn (an entry of the history that kept it)
    this.kept = 0; // how far the rows were scrolled when the list was last left, or its scroll came to rest
    this.resting = false; // a write of the scroll into the history entry is waiting for the scroll to rest
    this.first = new Promise((resolve) => { this.firstHere = resolve; }); // settles when the first list has its answer, or there is none
    this.want = null; // where the keyboard goes with the next drawing
    this.live = h('p', { class: 'sr-only fl-live', role: 'status' });
    this.body = h('div', { class: 'fl-body scroll' });
    this.body.addEventListener('scroll', () => this.scrolled());
    clear(this.root, this.live, this.body);
    this.draw();
  }

  // --- what is shown, and its address -----------------------------------------------------------------
  get address() {
    return this.hash;
  }

  // What the history entry of a list keeps: how far its rows were scrolled.
  get entry() {
    return { find: { scroll: this.kept } };
  }

  has(el) {
    return Boolean(el) && this.root.contains(el);
  }

  say(words) {
    this.live.textContent = words;
  }

  // Remembers how far the list is scrolled, and writes it into the list's history entry while the address
  // in the bar is still that list's: the list is about to be left (a row, a page, a choice, another tab),
  // or its scroll came to rest.
  keep() {
    if (this.state !== 'shown' || !this.isOpen()) return;
    this.kept = this.body.scrollTop || 0;
    if (this.nav.read() === this.hash) this.nav.replace(this.hash, this.entry);
  }

  scrolled() {
    if (this.resting) return;
    this.resting = true;
    this.later(() => {
      this.resting = false;
      this.keep();
    });
  }

  // A list the page asks for (a number of Home, a choice, a page of the list): one new history entry,
  // and the keyboard goes to the list's heading when it was in the screen or nowhere.
  open(given) {
    const query = findQuery(given);
    this.keep();
    if (adrift() || this.has(document.activeElement)) this.want = { act: 'title' };
    if (!query) return this.miss(null, { write: 'push' });
    this.query = query;
    this.hash = findAddress(query);
    if (this.nav.read() !== this.hash) this.nav.push(this.hash, null);
    this.restore = 0;
    return this.read();
  }

  // What a #find address names: typed, a link, Back or Forward, the page's first address. The list that
  // is on the screen already stays as it is (no request); its scroll comes back from the entry.
  openRoute(hash) {
    const query = parseFindAddress(hash);
    if (!query) return this.miss(hash);
    const address = findAddress(query);
    if (address !== hash && this.nav.read() === hash) this.nav.replace(address, this.nav.state()); // the same list, written in the contract's order
    const scroll = scrollOfState(this.nav.state());
    if (address === this.hash && this.state === 'shown' && !this.stale) {
      this.kept = scroll;
      this.body.scrollTop = scroll;
      return undefined;
    }
    if (address === this.hash && this.asking) { // the list is on its way already
      this.restore = scroll;
      return undefined;
    }
    this.query = query;
    this.hash = address;
    this.restore = scroll;
    return this.read();
  }

  // An address that names no list, or a list the server refuses as none.
  miss(hash, { write = null, error = null } = {}) {
    this.query = null;
    this.page = null;
    this.asking = null;
    this.error = error;
    this.state = 'none';
    if (hash !== null) this.hash = hash;
    else if (write) {
      this.hash = '#find';
      if (this.nav.read() !== this.hash) this.nav.push(this.hash, null);
    }
    latest('find'); // a read on its way is dropped
    this.draw();
    this.say(S.find.list.none);
    this.firstHere();
  }

  // The screen is on screen (again): a list whose read failed, or that the model was read again under
  // while another screen was open, is read now; one that is shown is where it was left.
  show() {
    if (this.query && (this.stale || this.state === 'failed') && !this.asking) this.read();
    else if (this.state === 'shown') this.body.scrollTop = this.kept;
  }

  // The page read the model again ("model changed", a retry after a failure): the list is read again,
  // at its page and where it is scrolled. An answer of the reading before is dropped; behind another
  // screen no read is waited for, and the place is the one kept when the list was left (a list that is
  // not displayed reports a scroll of 0). A list whose first answer is still on its way was never on
  // screen: it keeps the place it was going to (its top, or what its history entry kept).
  reload() {
    if (!this.query) return undefined;
    if (this.isOpen()) this.restore = this.body.scrollTop || 0;
    else if (this.state === 'shown') this.restore = this.kept;
    if (this.isOpen()) return this.read();
    this.stale = true;
    this.asking = null;
    return undefined;
  }

  async read() {
    const token = {};
    this.asking = token;
    this.stale = false;
    this.page = null; // the rows of the list before are not shown under this one's name
    this.error = null;
    this.state = 'reading';
    this.draw();
    this.say(S.find.list.readingOf(this.titleWords()));
    let payload;
    try {
      payload = await this.request('/api/find', { params: requestOf(this.query), signal: latest('find') });
    } catch (error) {
      if (this.asking !== token) return; // the viewer opened another list or page, or the model was read again: a late answer never acts
      this.asking = null;
      if (error.code === 'ABORTED') {
        this.stale = true; // read again when the screen is shown
        return;
      }
      if (error.code === 'INVALID_INPUT') { // the server knows no such list (a `none` number the project's cells do not have)
        this.miss(null, { error });
        return;
      }
      this.state = GONE.includes(error.code) ? 'gone' : 'failed';
      this.error = error;
      this.draw();
      this.say(this.state === 'gone' ? this.goneWords() : S.find.list.failedLead);
      this.firstHere();
      if (this.state === 'failed') this.onFailure(error);
      return;
    }
    if (this.asking !== token) return;
    this.asking = null;
    this.page = payload.result;
    this.state = 'shown';
    this.draw();
    this.kept = this.restore;
    this.body.scrollTop = this.restore;
    this.restore = 0;
    this.firstHere();
    const range = pageRange(this.page);
    this.say(this.page.total === null ? S.find.list.openedNoLedger(this.titleWords()) : range.rows.length ? S.find.list.opened(this.titleWords(), range.from, range.to, range.total)
      : range.past ? S.find.list.openedPast(this.titleWords(), range.total) : S.find.list.openedEmpty(this.titleWords()));
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  retry() {
    if (this.has(document.activeElement)) this.want = { act: 'title' }; // [Try again] goes with its error box
    this.read();
  }

  // A press on a Node row or on the rule a list of files is about: that Node on the Connections screen,
  // opened by `entry`. The list's entry keeps its scroll, so Back returns to the row.
  node(id, entry = 'link') {
    this.keep();
    this.openNode(id, entry);
  }

  // The Node a list of the reach is about, at the lens of that direction: back to its ladder. The rule a
  // list of files is about: back to its scope.
  ladder(id, lens) {
    this.keep();
    this.openAddress(focusAddress(id, lens));
  }

  // A press on a file row (the files of a rule's scope, the files of a reach): the screen of that file.
  file(id) {
    this.keep();
    this.openAddress(fileAddress(id));
  }

  // A press on a row of the lists of the ledger and the history, or on what such a list is narrowed to: the
  // screen of that document, input batch or ChangeSet (`kind` doc, batch, change).
  other(kind, id) {
    this.keep();
    this.openAddress(otherAddress(kind, id));
  }

  home() {
    this.keep();
    this.openHome();
  }

  review(address, names = []) {
    this.keep();
    this.openReview(address, names);
  }

  // --- drawing ------------------------------------------------------------------------------------------
  // The list's name in words: the server's title when the answer is here, else what the address says.
  titleWords() {
    const key = this.page ? this.page.head.title : this.query ? titleOfQuery(this.query) : null;
    return key ? S.find.list.title[key] || key : S.find.list.none;
  }

  held() {
    const el = document.activeElement;
    return el && el !== document.body && this.has(el) ? { act: el.dataset.act || null, at: el.dataset.at || null } : null;
  }

  find({ act, at = null }) {
    return act ? [...this.body.querySelectorAll(`[data-act=${act}]`)].find((el) => at === null || el.dataset.at === at) || null : null;
  }

  draw() {
    const held = this.held();
    const want = this.want;
    this.want = null;
    clear(this.body, this.state === 'shown' ? this.shown() : this.state === 'none' ? this.none() : this.state === 'reading' ? this.reading() : this.failed());
    this.body.setAttribute('aria-busy', String(this.state === 'reading'));
    const asked = want || held;
    if (!asked || (!want && !adrift())) return; // the keyboard is elsewhere, or still where it was
    const next = this.find(asked) || this.find({ act: 'title' });
    if (next) next.focus();
  }

  back() {
    return h('p', { class: 'fl-back' }, h('button', { type: 'button', class: 'link', title: S.find.list.backTitle, 'data-act': 'home', onclick: () => this.home() }, S.find.list.back));
  }

  none() {
    return h('section', { class: 'fl-start none' }, this.back(),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, S.find.list.none), h('p', { class: 'fl-lead' }, S.find.list.noneLead),
      this.error ? h('p', { class: 'note' }, h('code', null, this.error.code || ''), ' ', this.error.message || '') : null);
  }

  // The list while its answer is on its way: its name, what the address says of it, and that it is being read.
  reading() {
    return h('section', { class: 'fl-start reading' }, this.back(),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, this.titleWords()), this.subject(),
      h('p', { class: 'fl-reading note' }, S.find.list.reading));
  }

  failed() {
    const gone = this.state === 'gone';
    return h('section', { class: `fl-start ${gone ? 'gone' : 'failed'}` }, this.back(),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, this.titleWords()), this.subject(),
      h('p', { class: 'fl-lead' }, gone ? this.goneWords() : S.find.list.failedLead),
      gone ? h('p', { class: 'note' }, h('code', null, this.error.code), ' ', this.error.message || '') : [errorBox(this.error),
        h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => this.retry() }, S.retry)]);
  }

  // What is not there when a list is about something gone: a list of the ledger names an input batch or a
  // document of the ledger the server reads, every other list a record of the model.
  goneWords() {
    const L = S.find.list;
    return LEDGER_KINDS.includes(this.query.kind) && this.error.code === 'NOT_FOUND' ? L.goneLedger : L.gone[this.error.code];
  }

  layerName(layer) {
    return S.focus.group.layer(layer, this.layerNames()[layer] || '');
  }

  // What the list is a list of, where it has a subject: the cell's row, column and mark, the layer, the
  // rule (which opens as a Node), the document, the ChangeSet.
  subject() {
    const L = S.find.list;
    const q = this.query;
    const named = this.page ? this.page.head.subject : null;
    const col = q.col ? (VALUES.layers.includes(q.col) ? this.layerName(q.col) : S.focus.relation[q.col] || q.col) : null;
    let words = null;
    if (q.kind === 'nodes' && q.col) words = (VALUES.layers.includes(q.col) ? L.subject.cellLayer : L.subject.cellCode)(this.layerName(q.row), col, S.find.home.cellMark[q.mark]);
    else if (q.kind === 'nodes' && q.mark) words = L.subject.bar(this.layerName(q.row), S.find.home.barMark[q.mark]);
    else if (q.kind === 'suggested' && q.col) words = (VALUES.layers.includes(q.col) ? L.subject.cellLayer : L.subject.cellCode)(this.layerName(q.row), col, S.find.home.cellMark.suggested);
    else if ((q.kind === 'nodes' || q.kind === 'suggested') && q.row) words = L.subject.layer(this.layerName(q.row));
    else if (q.kind === 'files') {
      words = [L.subject.rule, ' ', named ? h('button', { type: 'button', class: 'fl-open', title: L.subject.scope(named.key), 'data-act': 'subject', onclick: () => this.ladder(named.id, 'scope') },
        h('span', { class: 'dot', style: { background: layerVar(named.layer) }, 'aria-hidden': 'true' }), h('code', { class: 'key' }, named.key), h('span', { class: 'fl-title' }, named.title),
        h('span', { class: 'fl-ladder' }, L.subject.toScope))
        : h('code', null, q.rule)];
    } else if (q.item === 'document') {
      words = [L.subject.document, ' ', named ? h('span', { class: 'fl-path' }, named.path) : h('code', null, q.file), q.row ? ` · ${L.subject.layer(this.layerName(q.row))}` : null];
    } else if (q.item === 'change') words = [L.subject.change, ' ', h('code', null, q.change)];
    else if (q.kind === 'batches' || q.kind === 'questions') words = this.ledgerSubject(q, named);
    else if (q.kind === 'changes' && q.node) {
      words = [L.subject.node, ' ', named ? h('button', { type: 'button', class: 'fl-open', title: L.subject.openNode(named.key), 'data-act': 'subject', onclick: () => this.node(named.id, 'changes') },
        h('span', { class: 'dot', style: { background: layerVar(named.layer) }, 'aria-hidden': 'true' }), h('code', { class: 'key' }, named.key), h('span', { class: 'fl-title' }, named.title))
        : [h('code', null, q.node), this.page ? ` ${L.subject.notInModel}` : null]];
    }
    else if (q.kind === 'reach') {
      words = [L.subject.reach[q.dir], ' ', named ? h('button', { type: 'button', class: 'fl-open', title: L.subject.ladder(named.key), 'data-act': 'subject',
        onclick: () => this.ladder(named.id, q.dir) }, h('span', { class: 'dot', style: { background: layerVar(named.layer) }, 'aria-hidden': 'true' }),
      h('code', { class: 'key' }, named.key), h('span', { class: 'fl-title' }, named.title), h('span', { class: 'fl-ladder' }, L.subject.toLadder)) : h('code', null, q.node),
      q.layer ? ` · ${L.subject.layer(this.layerName(q.layer))}` : null];
    }
    return words ? h('p', { class: 'fl-subject' }, words) : null;
  }

  // The input batch and the document a list of the ledger is narrowed to, each opening its screen: by the
  // answer's words when it has them (the batch's state, the document's path), else by the ID the address names.
  ledgerSubject(q, named) {
    const L = S.find.list;
    const parts = [];
    if (q.batch) {
      const batch = named && named.kind === 'batch' && named.id === q.batch ? named : null;
      parts.push([L.subject.batch, ' ', h('button', { type: 'button', class: 'fl-open', title: L.subject.openBatch(q.batch), 'data-act': 'subject', 'data-at': 'batch',
        onclick: () => this.other('batch', q.batch) }, h('code', { class: 'key' }, q.batch), batch ? h('span', { class: 'fl-title' }, S.focus.other.batchState[batch.state] || batch.state) : null)]);
    }
    if (q.document) {
      const doc = named && named.kind === 'document' && named.id === q.document ? named : null;
      parts.push([L.subject.document, ' ', h('button', { type: 'button', class: 'fl-open', title: L.subject.openDocument(doc ? doc.path : q.document), 'data-act': 'subject',
        'data-at': 'document', onclick: () => this.other('doc', q.document) }, doc ? h('span', { class: 'fl-path' }, doc.path) : h('code', null, q.document))]);
    }
    return parts.length ? parts.map((part, at) => [at ? ' · ' : null, part]) : null;
  }

  // Why a list of the ledger has no rows: the server reads no ledger (and the line that starts it with one),
  // or the ledger cannot be read (and why). Never a 0: the ledger gives no number.
  unavailable(why) {
    const L = S.find.list;
    const none = why.state === 'no_ledger';
    return h('div', { class: 'fl-unavailable', role: 'note' }, h('p', { class: 'fl-lead' }, h('b', null, none ? L.noLedger : L.unreadable)),
      h('p', { class: 'fl-lead' }, none ? L.noLedgerLead : L.unreadableLead),
      none && why.cli ? h('p', { class: 'fl-cli' }, restartButton(why.cli, this.toast)) : null,
      !none && why.error ? h('p', { class: 'note' }, h('code', null, why.error.code), ' ', why.error.message) : null);
  }

  shown() {
    const L = S.find.list;
    const { page } = this;
    const range = pageRange(page);
    const files = page.kind === 'files' || (page.kind === 'reach' && this.query.mark === 'files');
    const unit = files ? 'files' : page.kind === 'broken' ? 'records' : ['quality', 'findings'].includes(this.query.item) ? 'findings'
      : page.kind === 'changes' ? (this.query.every || this.query.node ? 'entries' : 'changesets') : UNIT[page.kind] || 'nodes';
    const unavailable = SOURCE_KINDS.includes(page.kind) ? page.head.unavailable : null; // a list of source-contract.json without a readable ledger
    if (unavailable) return h('header', { class: 'fl-head' }, this.back(), h('h3', { tabindex: '-1', 'data-act': 'title' }, this.titleWords()), this.subject(), this.unavailable(unavailable));
    const picks = choicesOf(this.query);
    const paged = this.page.offset > 0 || pagerOf(page).next !== null; // a list of one page has no pager
    const head = h('header', { class: 'fl-head' }, this.back(),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, this.titleWords()), this.subject(),
      h('p', { class: 'fl-total' }, h('b', null, L.total[unit](page.total)), range.rows.length ? h('span', { class: 'sub' }, ` · ${L.range(range.from, range.to, range.total)}`) : null),
      paged ? this.pager(range, true) : null,
      picks ? h('div', { class: 'fl-choices', role: 'group', 'aria-label': L.choose }, picks.choices.map((choice) => h('button', { type: 'button', class: 'small',
        'aria-pressed': String(choice.on), 'data-act': 'choice', 'data-at': choice.value || 'all', onclick: () => { if (!choice.on) this.open(choice.query); },
      title: picks.name === 'row' && choice.value ? this.layerName(choice.value) : null }, choice.value === null ? L.choice.unset[this.query.kind] || L.choice.all
        : picks.name === 'row' ? choice.value : picks.name === 'state' ? S.focus.other.batchState[choice.value] || choice.value : L.choice[this.query.kind][choice.value]))) : null,
      page.head.cli !== null ? h('p', { class: 'fl-cli' }, L.cli, ' ', cliButton(page.head.cli, this.toast), ' ',
        h('span', { class: 'note' }, page.head.field === '' ? L.fieldList : L.field(page.head.field))) // '': the command prints a list as long as the total
        : h('p', { class: 'fl-cli note' }, L.noCommand),
      page.cut !== null ? h('p', { class: 'fl-cut note', role: 'note' }, L.cut(page.cut.chars, Object.hasOwn(page.cut, 'bindings') ? page.cut.bindings : 0)) : null); // {chars}, or {chars, bindings} on a page of files of a reach
    const own = { documents: this.docRow, batches: this.batchRow, questions: this.questionRow, changes: this.changeRow }[page.kind]; // the lists of the ledger and the history
    const rows = range.rows.map((row, at) => (own ? own.call(this, row, at) : page.kind === 'files' ? this.fileRow(row, at) : page.kind === 'broken' ? this.recordRow(row, at)
      : files ? this.boundRow(row, at) : this.nodeRow(row, at)));
    return [head,
      rows.length ? h('ul', { class: 'fl-rows', 'data-kind': page.kind, 'aria-label': L.rows(this.titleWords(), range.from, range.to, range.total) }, rows)
        : range.past ? h('p', { class: 'fl-empty past' }, L.past(range.total), ' ', h('button', { type: 'button', class: 'small', 'data-act': 'first', onclick: () => this.turn(0) }, L.first))
          : h('p', { class: 'fl-empty' }, L.empty),
      paged ? this.pager(range, false) : null];
  }

  // The way to the first, the previous and the next page. It stands twice: under the rows, with which rows
  // of how many, and in the head, since the keyboard lands on the heading after every page and the buttons
  // are three stops from there, not behind the 50 rows. A button that cannot be pressed says so by
  // aria-disabled: one that is switched off loses the keyboard.
  pager(range, top) {
    const L = S.find.list;
    const to = pagerOf(this.page);
    const button = (act, offset, label, title) => h('button', { type: 'button', class: 'small', title, 'data-act': act, 'aria-disabled': String(offset === null),
      onclick: () => { if (offset !== null) this.turn(offset); } }, label);
    return h('nav', { class: top ? 'fl-pager top' : 'fl-pager', 'aria-label': L.pages }, button('first', to.first, L.firstShort, L.first), button('prev', to.prev, S.focus.group.prev, null),
      top ? null : h('span', { class: 'sub fl-range' }, range.rows.length ? L.range(range.from, range.to, range.total) : L.past(range.total)),
      button('next', to.next, S.focus.group.next, null));
  }

  turn(offset) {
    this.open({ ...this.query, offset });
  }

  marks(marks) {
    const M = S.focus.marks;
    const missing = marks.missing.length ? `${M.missing}: ${marks.missing.map((name) => S.focus.relation[name] || name).join(', ')}` : null;
    const shown = [marks.suggestedOnly ? ['suggestedOnly', M.suggestedOnly] : null, marks.isolated ? ['isolated', M.isolated] : null, missing ? ['missing', missing] : null].filter(Boolean);
    return shown.length ? h('span', { class: 'fl-marks' }, shown.map(([name, words]) => h('span', { class: 'fl-mark', title: S.focus.markTitle[name] },
      h('span', { 'aria-hidden': 'true' }, `${ROW_MARK[name]} `), words))) : null;
  }

  // Why a row is in the list, in words made of what the server says of it. A file is named by its path
  // and a unit by its name; an Edge by its type and the Node at its other end.
  why(why) {
    const W = S.find.list.why;
    const M = S.find.list.whyMore;
    if (why.kind === 'edges') {
      return [W.edges, ' ', counts(why.confirmed, why.suggested), why.via ? [' · ', statusMark(why.via.status), `${why.via.type} → `, h('code', null, why.via.node.key)] : null];
    }
    if (why.kind === 'bindings') {
      return [W.bindings(S.focus.relation[why.relation] || why.relation), ' ', counts(why.confirmed, why.suggested),
        why.via ? [' · ', statusMark(why.via.status), h('span', { class: 'fl-path' }, why.via.path), why.via.unit !== null ? [' ', h('code', { class: 'fl-unit' }, why.via.unit)] : null] : null,
        why.conditioned ? ` · ${M.conditioned(why.conditioned)}` : null];
    }
    if (why.kind === 'expected') return [W.expected(S.focus.relation[why.relation] || why.relation), why.conditioned ? ` · ${M.conditioned(why.conditioned)}` : null];
    if (why.kind === 'scope') return W.scope(why.patterns, why.issues, why.deviating);
    if (why.kind === 'glob') {
      const named = why.matched.slice(0, GLOBS);
      return [W.glob, ' ', named.map((pattern, at) => [at ? ', ' : null, h('code', null, pattern)]),
        why.matchedTotal > named.length ? ` ${M.more(why.matchedTotal - named.length)}` : null];
    }
    if (why.kind === 'record') return this.page.kind === 'changes' ? S.find.list.change.record : W.record(why.errors); // a ChangeSet record file, or a broken record
    if (why.kind === 'finding') return W.finding(why.rule, why.nodes);
    if (why.kind === 'source') return W.source[why.exact ? 'exact' : 'approx'];
    if (why.kind === 'change') return W.change[why.trigger ? 'trigger' : 'written'];
    if (why.kind === 'reach') {
      const R = S.find.list.reachWhy;
      return [S.focus.reach.depth(why.depth), ' · ', S.focus.reach.basis[why.basis] || why.basis, ' · ', R.via, ' ', statusMark(why.via.status), `${why.via.type} `,
        R.viaFrom(h('code', null, why.via.node.key))];
    }
    if (why.kind === 'break') return breakWords(why).join(' · ');
    if (why.kind === 'bound' && this.page.kind === 'reach') return S.find.list.reachWhy.bound(why.nodes);
    if (why.kind === 'open') return W.open(why.sections); // the lists of the ledger and the history: a document, an input batch, a question, a history entry
    if (why.kind === 'indexed') return W.indexed(why.open);
    if (why.kind === 'document' && this.page.kind === 'batches') return W.document(why.sections);
    if (why.kind === 'recorded') return W.recorded;
    if (why.kind === 'entry') return W.entry(S.focus.other.change.source[why.source] || why.source);
    if (why.kind === 'roles') return W.roles(relevance(why.roles, S.hist.role, S.hist.attempt).join(', '));
    return typeof W[why.kind] === 'string' ? W[why.kind] : why.kind; // layer, marks, bound, item, breaks, ledger, state
  }

  // A Node row: the layer by colour, key, title, type, lifecycle, the marks by symbol and word, and why
  // it is here. A press opens the Node (a rule at its scope, a workflow at its reach down: entry `rules`,
  // `workflows`). A rule adds its status and the numbers of its files, each opening that list; a Node with
  // suggested connections only adds the way to review them.
  nodeRow(row, at) {
    const L = S.find.list;
    const kind = this.page.kind;
    const coverage = kind === 'rules' ? h('span', { class: 'fl-cover' }, h('span', { class: 'fl-rstatus' }, L.ruleStatus[row.status] || row.status),
      COVERAGE.map(([field, judgement]) => {
        const n = row.coverage[field];
        const name = L.coverageName(row.key, L.coverage[field], n);
        return h('span', { class: 'fl-cnum' }, `${L.coverage[field]} `, n
          ? h('button', { type: 'button', class: 'link', title: name, 'aria-label': name, 'data-act': 'cover', 'data-at': `${at}/${field}`,
            onclick: () => this.open({ kind: 'files', rule: row.id, ...(judgement ? { judgement } : {}) }) }, String(n))
          : h('span', { class: 'zero', title: name }, h('span', { 'aria-hidden': 'true' }, '0'), h('span', { class: 'sr-only' }, name)));
      })) : null;
    const review = kind === 'suggested' && row.review.suggested > 0 ? h('button', { type: 'button', class: 'small fl-review', title: S.focus.group.reviewTitle,
      'aria-label': `${S.focus.group.reviewTitle} ${row.key}`, 'data-act': 'review', 'data-at': String(at), onclick: () => this.review(row.review.address) }, S.focus.group.review)
      : kind === 'reach' && row.why.kind === 'break' && row.why.review ? this.breakReview(row, at) : null;
    const reach = kind === 'workflows' ? this.reachNumbers(row, at) : null;
    return h('li', { class: 'fl-row' },
      h('button', { type: 'button', class: 'fl-open', title: `${row.key} ${row.title}`, 'data-act': 'row', 'data-at': String(at), onclick: () => this.node(row.id, ENTRY[kind] || 'link') },
        h('span', { class: 'dot', style: { background: layerVar(row.layer) }, 'aria-hidden': 'true' }), h('code', { class: 'key' }, row.key), h('span', { class: 'fl-title' }, row.title)),
      h('span', { class: 'fl-meta' }, h('span', { class: 'fl-layer' }, row.layer), ' ', h('span', { class: 'fl-type' }, row.type), ' ',
        h('span', { class: 'fl-life' }, h('span', { 'aria-hidden': 'true' }, `${LIFECYCLE_MARK[row.lifecycle] || '·'} `), S.focus.lifecycle[row.lifecycle] || row.lifecycle),
        row.standing === 'estimate' ? h('span', { class: 'pill estimate', title: S.estimateTitle([]) }, S.estimate) : null),
      this.marks(row.marks), h('span', { class: 'fl-why' }, this.why(row.why)), coverage, reach, review);
  }

  // The review entry of a break: the suggested Edges on the way to it, in the Review tab. K is counted on
  // the model; the queue can show fewer, and the title says so.
  breakReview(row, at) {
    const { suggested, address } = row.why.review;
    const name = S.focus.reach.reviewTitle(suggested, row.key);
    return h('button', { type: 'button', class: 'small fl-review', title: name, 'aria-label': name, 'data-act': 'review', 'data-at': String(at),
      onclick: () => this.review(address, wayNames(this.page ? this.page.head.subject : null, row)) }, S.focus.reach.review(suggested));
  }

  // The downward reach of a workflow in four numbers (its ladder's totals and breaks), each opening its
  // list of the reach; 0 is text.
  reachNumbers(row, at) {
    const L = S.find.list;
    return h('span', { class: 'fl-cover fl-reach' }, VALUES.reachMarks.map((mark) => {
      const n = row.reach[mark];
      const name = L.reachName(row.key, L.reachWord[mark], n);
      return h('span', { class: 'fl-cnum' }, `${L.reachMark[mark]} `, n
        ? h('button', { type: 'button', class: 'link', title: name, 'aria-label': name, 'data-act': 'reach', 'data-at': `${at}/${mark}`,
          onclick: () => this.open({ kind: 'reach', node: row.id, dir: 'down', mark }) }, String(n))
        : h('span', { class: 'zero', title: name }, h('span', { 'aria-hidden': 'true' }, '0'), h('span', { class: 'sr-only' }, name)));
    }));
  }

  // A file of a step of the reach: its path, the file's own state, up to 6 of its bindings to the Nodes
  // of the list (relation, status, unit name, the Node) and how many Nodes they bind. A press on the path
  // opens the file's screen.
  boundRow(row, at) {
    const bound = row.bindings.slice(0, BINDINGS);
    return h('li', { class: 'fl-row fl-file' }, this.path(row, at),
      row.condition ? h('span', { class: 'fl-meta' }, h('span', { class: 'pill' }, S.focus.group.condition[row.condition] || row.condition)) : null,
      bound.length ? h('span', { class: 'fl-binds' }, bound.map((binding) => h('span', { class: 'fl-bind' }, `${S.focus.relation[binding.relation] || binding.relation} `,
        statusMark(binding.status), binding.unit !== null ? [h('code', { class: 'fl-unit' }, binding.unit), ' '] : null, '→ ', h('code', { class: 'key' }, binding.node.key))),
      row.bindingTotal > bound.length ? h('span', { class: 'fl-bind more' }, S.find.list.whyMore.more(row.bindingTotal - bound.length)) : null) : null,
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // A file row: its path, the judgement, the file's own state, up to 6 bindings (relation, status,
  // unit name) and the glob that put it in the scope. A press on the path opens the file's screen.
  fileRow(row, at) {
    const L = S.find.list;
    const bound = row.bindings.slice(0, BINDINGS);
    return h('li', { class: 'fl-row fl-file' }, this.path(row, at),
      h('span', { class: 'fl-meta' }, h('span', { class: 'fl-judge' }, L.judgement[row.judgement] || row.judgement),
        row.condition ? [' ', h('span', { class: 'pill' }, S.focus.group.condition[row.condition] || row.condition)] : null),
      bound.length ? h('span', { class: 'fl-binds' }, bound.map((binding) => h('span', { class: 'fl-bind' }, `${S.focus.relation[binding.relation] || binding.relation} `,
        statusMark(binding.status), binding.unit !== null ? h('code', { class: 'fl-unit' }, binding.unit) : null)),
      row.bindingTotal > bound.length ? h('span', { class: 'fl-bind more' }, L.whyMore.more(row.bindingTotal - bound.length)) : null) : null,
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // The path of a file row, as the control that opens the file's screen.
  path(row, at) {
    return h('button', { type: 'button', class: 'fl-open fl-path', title: row.path, 'data-act': 'file', 'data-at': String(at), onclick: () => this.file(row.id) }, row.path);
  }

  // A broken record: what it is, its id, its file and what is wrong with it. A press shows the record in the details.
  recordRow(row, at) {
    const B = S.broken;
    return h('li', { class: 'fl-row fl-record' },
      h('button', { type: 'button', class: 'fl-open', title: row.path, 'data-act': 'row', 'data-at': String(at), onclick: () => this.openBroken(row.path) },
        h('span', { class: 'fl-entity' }, B.entity[row.entity] || row.entity), h('code', { class: 'key' }, row.id),
        row.key !== null ? h('span', { class: 'fl-title' }, row.key) : null),
      h('span', { class: 'fl-meta' }, row.layer !== null ? [h('span', { class: 'fl-layer' }, row.layer), ' '] : null, h('span', { class: 'fl-path' }, row.path)),
      h('span', { class: 'fl-cause' }, B.cause[row.cause] || row.cause), h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // --- the rows of the lists of the ledger and the history ------------------------------------------------
  // The first document of an input batch or a question, opening its screen, and how many more it names.
  firstDocument(row, at) {
    if (!row.first) return null;
    return [h('button', { type: 'button', class: 'link fl-path', title: S.find.list.subject.openDocument(row.first.path), 'data-act': 'doc', 'data-at': String(at),
      onclick: () => this.other('doc', row.first.id) }, row.first.path), row.documents > 1 ? ` ${S.focus.source.more(row.documents - 1)}` : null];
  }

  // A document of the ledger's index: its path (a press opens document Focus), classification and split, its
  // sections by state (symbol and word), the Nodes made from it, its input batches and recorded questions,
  // the registered file at its path (its screen), and why it is here.
  docRow(row, at) {
    const D = S.find.list.doc;
    const O = S.focus.other;
    return h('li', { class: 'fl-row fl-doc' },
      h('button', { type: 'button', class: 'fl-open fl-path', title: S.find.list.subject.openDocument(row.path), 'data-act': 'row', 'data-at': String(at),
        onclick: () => this.other('doc', row.id) }, row.path),
      h('span', { class: 'fl-meta' }, h('span', { class: 'pill' }, row.classification), ' ', O.doc.split[row.split] || row.split, ' · ', D.sections(row.sections)),
      h('span', { class: 'fl-cover fl-states' }, SECTION_STATES.filter((state) => row.states[state] > 0).map((state) => h('span', { class: 'fl-cnum' },
        h('span', { 'aria-hidden': 'true' }, `${SECTION_MARK[state]} `), `${O.sectionState[state]} ${row.states[state]}`))),
      h('span', { class: 'fl-meta' }, D.nodes(row.nodes.exact, row.nodes.approximate), ' · ', D.batches(row.batches), ' · ', D.questions(row.questions, row.blocking),
        row.file ? [' · ', h('button', { type: 'button', class: 'link', title: D.fileTitle, 'data-act': 'file', 'data-at': String(at), onclick: () => this.file(row.file.id) }, D.file)] : null),
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // An input batch: its ID and state in words (a press opens input batch Focus), the ledger revision it was made
  // in, its Proposal and the ChangeSet it expects, its sections and documents (the first opens its screen), the
  // Nodes it created, its recorded questions and assumptions, and why it is here.
  batchRow(row, at) {
    const B = S.find.list.batch;
    const O = S.focus.other;
    return h('li', { class: 'fl-row fl-batch' },
      h('button', { type: 'button', class: 'fl-open', title: S.find.list.subject.openBatch(row.id), 'data-act': 'row', 'data-at': String(at), onclick: () => this.other('batch', row.id) },
        h('code', { class: 'key' }, row.id), h('span', { class: 'fl-title' }, O.batchState[row.state] || row.state)),
      h('span', { class: 'fl-meta' }, O.batch.revision(row.revision), ' · ', row.proposalId ? [`${O.batch.proposal} `, h('code', null, row.proposalId)] : O.batch.noProposal,
        row.changeSetId ? [' · ', `${O.batch.expected} `, h('code', null, row.changeSetId)] : null),
      h('span', { class: 'fl-meta' }, B.sections(row.sections, row.documents), row.first ? [' · ', this.firstDocument(row, at)] : null),
      h('span', { class: 'fl-meta' }, B.counts(row.nodes, row.questions, row.blocking, row.assumptions)),
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // A recorded question: blocking or not in words, and its text (a press opens the input batch that recorded
  // it), the batch with its state, the question's ID, its first document (its screen) and its related Nodes.
  questionRow(row, at) {
    const Q = S.find.list.question;
    const O = S.focus.other;
    return h('li', { class: 'fl-row fl-question' },
      h('button', { type: 'button', class: 'fl-open', title: Q.open(row.batchId), 'data-act': 'row', 'data-at': String(at), onclick: () => this.other('batch', row.batchId) },
        h('span', { class: 'fl-block' }, row.blocking ? O.blocking : O.notBlocking), h('span', { class: 'fl-title' }, row.text)),
      h('span', { class: 'fl-meta' }, `${Q.batch} `, h('code', null, row.batchId), ` (${O.batchState[row.batchState] || row.batchState}) · `, h('code', null, row.id),
        row.first ? [' · ', this.firstDocument(row, at)] : null, ' · ', Q.nodes(row.nodes)),
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }

  // A history entry: its ID and trigger reason (a press opens ChangeSet Focus), its status, execution and
  // where its record is in words, when it happened, its trigger, its approval, how many operations and Nodes
  // it touched, its request hash (or that it has no journal), and why it is here.
  changeRow(row, at) {
    const C = S.find.list.change;
    const X = S.focus.other.change;
    const time = row.occurredAt || row.appliedAt || row.createdAt;
    return h('li', { class: 'fl-row fl-change' },
      h('button', { type: 'button', class: 'fl-open', title: C.open(row.id), 'data-act': 'row', 'data-at': String(at), onclick: () => this.other('change', row.id) },
        h('code', { class: 'key' }, row.id), h('span', { class: 'fl-title' }, row.trigger.reason || C.noReason)),
      h('span', { class: 'fl-meta' }, X.status[row.status] || row.status, ' · ', S.focus.other.execution[row.executionStatus] || row.executionStatus,
        row.source === 'changeset' ? null : [' · ', X.source[row.source] || row.source], time ? [' · ', localTime(time)] : null),
      h('span', { class: 'fl-meta' }, `${X.trigger} ${row.trigger.entity}`, row.trigger.targetId ? [' ', h('code', null, row.trigger.targetId)] : null,
        ` · ${X.approval} `, approvalWords(row.approval, S, localTime, S.focus.approval.approvedFact), ' · ', C.counts(row.operations, row.impacts), ' · ',
        row.requestHash ? [`${X.requestHash} `, h('code', { title: row.requestHash }, short(row.requestHash, 12))] : X.noHash),
      h('span', { class: 'fl-why' }, this.why(row.why)));
  }
}
