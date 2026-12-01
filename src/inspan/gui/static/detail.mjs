// Right panel: one Node in eight tabs under a summary-first header (its brief and counts that open the
// tabs). Each tab loads its own Core result on first view. A broken
// record (result.broken) gets its own three tabs: the record with its errors and file text, its
// detached Edges and reference slots (Nodes only), and its history.
import { api } from './api.mjs';
import { card, clear, cliButton, errorBox, h, layerSoftVar, layerTextVar, layerVar, localTime, short, table } from './dom.mjs';
import { foldDefault, foldKeys, renderContent } from './content.mjs';
import { brokenTitle, othersToRepair, unavailable } from './broken.mjs';
import { S } from './i18n.mjs';
import { renderSource } from './source.mjs';

// --- pure helpers (no DOM; tests/detail.test.mjs) ---------------------------------------------

export const HISTORY_PAGE = 20; // ChangeSets one request of the history tab asks for

// The history tab's list: pages are appended in the order they were asked for. A ChangeSet that is
// already listed is not repeated (the history can grow between two requests, which shifts offsets).
export function historyState() {
  return { items: [], total: 0, offset: 0, hasMore: false, cli: null, cliRows: null };
}

// Adds one /api/history page to the state and returns the rows that are new.
export function addHistoryPage(state, payload) {
  const page = payload.result;
  const seen = new Set(state.items.map((item) => item.changeSetId));
  const fresh = page.items.filter((item) => !seen.has(item.changeSetId));
  state.items.push(...fresh);
  state.total = page.total;
  state.offset = page.offset + page.items.length;
  state.hasMore = Boolean(page.hasMore);
  // The card's command prints the rows the card shows: gui.shown is the command for every ChangeSet
  // from the newest to the end of this page, and `rows` how many of them one `inspan log` call prints.
  const shown = payload.gui.shown;
  if (shown) {
    state.cli = shown.cli;
    state.cliRows = shown.rows;
  } else if (!state.cli) {
    state.cli = payload.gui.cli; // an empty page, or a server from before gui.shown
  }
  return fresh;
}

// How many rows the card's command prints when that is fewer than the card lists (one `inspan log`
// call prints at most 100), else 0: the card then says so next to its count.
export function historyCommandShort(state) {
  return state.cliRows !== null && state.cliRows < state.items.length ? state.cliRows : 0;
}

// How many rows the next request brings (0: every ChangeSet is listed).
export function historyRemaining(state, page = HISTORY_PAGE) {
  return state.hasMore ? Math.max(1, Math.min(page, state.total - state.offset)) : 0;
}

// Why a ChangeSet is in a record's history, as words: the roles of `inspan log --node` (`matches`).
// A role seen only in an attempt that was not applied says so; one also seen in the applied
// ChangeSet is listed once. An unknown role is shown as it is.
export function relevance(matches, labels, attempt) {
  const roles = matches || [];
  const out = [];
  for (const role of roles) {
    const tried = role.startsWith('attempt_');
    const name = tried ? role.slice('attempt_'.length) : role;
    if (tried && roles.includes(name)) continue;
    const label = labels[name] || name;
    const text = tried ? attempt(label) : label;
    if (!out.includes(text)) out.push(text);
  }
  return out;
}

// [['edge.create', 6], ['artifact.update', 13]]: what a ChangeSet did, counted by entity and action.
export function operationCounts(operations) {
  const counts = new Map();
  for (const op of operations || []) {
    const name = `${op.entity}.${op.action}`;
    counts.set(name, (counts.get(name) || 0) + 1);
  }
  return [...counts];
}

// One `requiredBy` entry of Core (approval.py) in the UI language: the label of its rule, for the
// Balanced review of its reason code. Null when the strings have none (a rule newer than this page).
export function reasonLabel(entry, labels = S.hist) {
  if (entry.rule === 'balanced_review') {
    const text = (labels.balanced || {})[entry.reason];
    return text ? labels.balancedRule(text) : null;
  }
  return (labels.rule || {})[entry.rule] || null;
}

// One reason as the card shows it, {label, detail}: the label of the UI language and, as `detail`,
// Core's own sentence (English; it can name layers, risks or operations) when it says something
// else. Where Core's sentence only goes on from the label, as in English, it is shown alone; a
// rule without a label shows what Core said.
export function approvalReason(entry, labels = S.hist) {
  const said = entry.message || '';
  const label = reasonLabel(entry, labels);
  if (!label) return { label: said || entry.reason || entry.rule || '', detail: '' };
  const goesOn = said.toLowerCase().startsWith(label.toLowerCase());
  return { label: goesOn && said.length > label.length ? said : label, detail: goesOn ? '' : said };
}

// What a trace says about approval: the requirement Core computed (of the committed attempt, else
// of the latest attempt) as {required, mode, reasons: [{label, detail}]}, or null when no attempt
// recorded one. The same reason is listed once.
export function approvalRequirement(trace, labels = S.hist) {
  const latest = (trace.transactions || [])[0];
  const requirement = trace.approvalRequirement || (latest && latest.approvalRequirement) || null;
  if (!requirement) return null;
  const reasons = [];
  for (const item of requirement.requiredBy || []) {
    const reason = approvalReason(item, labels);
    if (reason.label && !reasons.some((listed) => listed.label === reason.label && listed.detail === reason.detail)) reasons.push(reason);
  }
  // Applied under deferred review (approval.deferReview): not required before Apply, the reasons are reviewed after it.
  const deferred = Boolean(requirement.deferral && requirement.deferral.status === 'deferred');
  return { required: Boolean(requirement.required), mode: requirement.effectiveMode || '', reasons, ...(deferred ? { deferred } : {}) };
}

// A before/after value as text a reviewer can read whole: short values on one line, longer ones as
// indented JSON (the cell wraps and scrolls; nothing is cut). A side that does not exist is a dash.
export function diffValue(value) {
  if (value === undefined) return '—';
  const line = JSON.stringify(value);
  return line.length <= 60 || typeof value !== 'object' || value === null ? line : JSON.stringify(value, null, 2);
}

// What a file binding points at inside the Node: {path, label} for a binding with a nodePath
// (label: the step name or text found there, '' when the path holds nothing readable), null for a
// binding to the whole Node.
export function bindingTarget(node, nodePath) {
  if (!nodePath) return null;
  let value = node;
  for (const part of nodePath.split('/').slice(1)) {
    const key = part.replace(/~1/g, '/').replace(/~0/g, '~');
    value = value !== null && typeof value === 'object' ? value[key] : undefined;
    if (value === undefined) break;
  }
  let label = '';
  if (typeof value === 'string') label = value;
  else if (value && typeof value === 'object' && !Array.isArray(value)) {
    label = ['step', 'name', 'title', 'what', 'label'].map((key) => value[key]).find((text) => typeof text === 'string') || '';
  }
  return { path: nodePath, label: label.length > 80 ? `${label.slice(0, 79)}…` : label };
}

// The badge tone of a recorded test run: only a failed run is an error; a run that found no tests
// (or an outcome this GUI does not know) is a warning, not a failure.
export function runTone(outcome) {
  return outcome === 'passed' ? 'ok' : outcome === 'failed' ? 'err' : 'warn';
}

// The two badges of the detail head from what was recorded of the Node (gui.verification:
// implementation_check.node_verification): its content review and its code. Each says the real state;
// only a gap is a warning (a failure an error), and the tooltip keeps what Inspan does and does not check.
const CONTENT_TONE = { reviewed: 'ok', failed: 'err', outdated: 'warn', none: 'muted', unavailable: 'warn' };
export function verificationBadges(verification) {
  if (!verification) return [];
  const V = S.verify;
  const { content = {}, implementation = {} } = verification;
  const why = (said) => [said, V.basis].filter(Boolean).join(' ');
  const review = content.reviewId ? V.review(content.reviewId, content.changeSetId, content.nodeRevision)
    : content.state === 'none' ? V.noReview : content.error && content.error.message;
  const code = implementation.state;
  const gaps = (implementation.gaps || []).map((gap) => V.code[gap] || gap);
  const codeSaid = code === 'confirmed' ? V.confirmed(implementation.files, implementation.run && implementation.run.id)
    : code === 'not_expected' ? V.notExpected
      : gaps.length ? V.gaps(gaps.join(', ')) : implementation.error && implementation.error.message;
  const codeTone = code === 'confirmed' ? 'ok' : code === 'not_expected' ? 'muted' : code === 'test_failed' ? 'err' : 'warn';
  return [
    h('span', { class: `badge plain ${CONTENT_TONE[content.state] || 'warn'}`, 'data-verify': 'content', title: why(review) },
      V.content[content.state] || content.state),
    h('span', { class: `badge plain ${codeTone}`, 'data-verify': 'code', title: why(codeSaid) }, V.code[code] || code),
  ];
}

// The badge of a Node with design lag (gui.designLag: design_lag.vanished of this Node): the identifiers it states
// that the code had and live code no longer has. None while the Node has none, or the check is off.
export function lagBadge(lag) {
  const terms = (lag && lag.terms) || [];
  if (!terms.length) return [];
  const said = terms.join(', ');
  return [h('span', { class: 'badge plain warn', 'data-verify': 'lag', title: S.verify.lagSaid(said) }, `${S.verify.lag}: ${said}`)];
}

// The records a traversal could not follow (gui.incompleteRecords), optionally only the Edges that
// touch one Node (the links tab). null when there is nothing to say.
export function incompleteFor(records, nodeId = null) {
  if (!records) return null;
  const edges = (records.edges || []).filter((edge) => !nodeId || edge.from === nodeId || edge.to === nodeId);
  const nodes = nodeId ? [] : records.nodes || [];
  return nodes.length || edges.length ? { nodes, edges } : null;
}

const INCOMPLETE_SHOWN = 8; // records one "incomplete" note lists before it counts the rest

export const BRIEF_CHARS = 200; // characters of content.description the header shows when a Node has no summary
const SENTENCE = /^.*?(?:[.!?](?=\s|$)|[。！？])/;

// What the header says the Node is, before any tab: {text, source, cut}. The Node's summary whole
// (source 'summary'); without one, the first sentence of content.description, cut to `limit`
// characters (source 'description', `cut` when the description says more). Same rules as
// gui_api.brief, which cuts the neighbours' briefs on the links tab to 160 characters.
export function brief(node, limit = BRIEF_CHARS) {
  const summary = node && typeof node.summary === 'string' ? node.summary.trim() : '';
  if (summary) return { text: summary, source: 'summary', cut: false };
  const content = node && node.content;
  const description = content && typeof content === 'object' && typeof content.description === 'string'
    ? content.description.replace(/\s+/g, ' ').trim() : '';
  if (!description) return { text: '', source: null, cut: false };
  const found = SENTENCE.exec(description);
  const chars = Array.from(found ? found[0] : description); // code points, as gui_api.brief counts them
  const text = chars.length > limit ? `${chars.slice(0, limit - 1).join('').trimEnd()}…` : chars.join('');
  return { text, source: 'description', cut: text !== description };
}

// The links tab's Edges of one side by Edge type, types in name order: [{type, edges}]. A card with at
// most LINKS_OPEN Edges starts with its groups open.
export const LINKS_OPEN = 8;
export function edgeGroups(edges) {
  const groups = new Map();
  for (const edge of edges) {
    if (!groups.has(edge.type)) groups.set(edge.type, []);
    groups.get(edge.type).push(edge);
  }
  return [...groups].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([type, list]) => ({ type, edges: list }));
}

// The groups of one side with the true size of each type (gui.lists.edges.in|out.types, of every Edge):
// [{type, edges, total}]. A type whose Edges are all on later pages is a group with no rows yet. Without
// `types` (an answer that carries every Edge) a group's total is its rows.
export function sideGroups(edges, types = null) {
  const groups = edgeGroups(edges).map((group) => ({ ...group, total: group.edges.length }));
  if (!types) return groups;
  for (const [type, total] of Object.entries(types)) {
    const found = groups.find((group) => group.type === type);
    if (found) found.total = Math.max(total, found.edges.length);
    else groups.push({ type, edges: [], total });
  }
  return groups.sort((a, b) => (a.type < b.type ? -1 : a.type > b.type ? 1 : 0));
}

// --- lists the detail answer carries in part (gui_api.DETAIL_ROWS rows each) ---------------------
// The cache keeps each answer as the server sent it. The panel draws a working copy (workingCopy) and
// appends the pages of GET /api/nodes/{id}/list to it, so appended rows live only while that Node is on
// screen: another Node, a newer model (reset) or a page of another model drops them.

export const DETAIL_ROWS = 200; // rows of each list in the detail answer, and of one page of its list route
export const DETAIL_LISTS = ['edges', 'impact', 'references', 'views', 'artifacts', 'suggestedNeighbors'];

// The rows of one list as a payload holds them (the impact tab's narrowed answer holds `result.impact` too).
export function listRows(payload, kind) {
  const { result, gui } = payload;
  if (kind === 'references') return result.references.references;
  if (kind === 'suggestedNeighbors') return gui.suggestedNeighbors;
  return result[kind];
}

// {total, shown} of one list: `total` from gui.lists (every row), `shown` the rows held now. An answer
// without gui.lists carries every row.
export function listFacts(payload, kind) {
  const shown = (listRows(payload, kind) || []).length;
  const facts = (payload.gui.lists || {})[kind];
  return { ...(facts || {}), total: facts ? Math.max(facts.total, shown) : shown, shown };
}

// A copy of a detail answer that pages can be appended to without touching the cached answer.
export function workingCopy(payload) {
  if (!payload || !payload.result || payload.result.broken) return payload;
  const { result, gui } = payload;
  const list = (value) => (Array.isArray(value) ? [...value] : value);
  return {
    result: { ...result, edges: list(result.edges), impact: list(result.impact), views: list(result.views), artifacts: list(result.artifacts),
      references: result.references ? { ...result.references, references: list(result.references.references) } : result.references },
    gui: { ...gui, neighbors: { ...(gui.neighbors || {}) }, neighborSummaries: { ...(gui.neighborSummaries || {}) },
      suggestedNeighbors: list(gui.suggestedNeighbors), lists: { ...(gui.lists || {}) } },
  };
}

// Adds one page of /api/nodes/{id}/list to a working copy (labels and briefs too) and returns its rows.
export function appendPage(payload, kind, page) {
  const rows = listRows(payload, kind);
  rows.push(...page.result.rows);
  Object.assign(payload.gui.neighbors, page.gui.neighbors || {});
  if (page.gui.neighborSummaries) payload.gui.neighborSummaries = { ...(payload.gui.neighborSummaries || {}), ...page.gui.neighborSummaries };
  payload.gui.lists = { ...(payload.gui.lists || {}), [kind]: { ...((payload.gui.lists || {})[kind] || {}), total: page.result.total, shown: rows.length } };
  return page.result.rows;
}

// What names one row of a list on the page (its `data-row`): `<kind>:<key>`.
export function rowKey(kind, row) {
  if (kind === 'impact') return `${kind}:${row.nodeId}`;
  if (kind === 'references') return `${kind}:${row.entity}:${row.targetId}:${row.path}`;
  return `${kind}:${row.id}`;
}

const CONTENT_MODE = 'inspan:content-view';

// The chosen content view (structured or JSON) is a per-viewer preference.
function contentMode(set) {
  try {
    if (set) window.localStorage.setItem(CONTENT_MODE, set);
    return window.localStorage.getItem(CONTENT_MODE) === 'json' ? 'json' : 'structured';
  } catch {
    return set || 'structured';
  }
}

const TABS = ['content', 'links', 'impact', 'code', 'refs', 'source', 'history', 'quality'];
const BROKEN_TABS = ['record', 'links', 'history'];
const LRU_SIZE = 20;

export class DetailPanel {
  // `idPrefix` keeps element ids unique when a second panel lives in another view. `slot`: the
  // element that stands in the panel's edit slot (the Review tab's evidence panel); a panel that
  // has one and shows no Node shows the slot alone.
  constructor(root, { onNavigate, toast, idPrefix = '', slot = null }) {
    this.root = root;
    this.slot = slot;
    this.onNavigate = onNavigate;
    this.toast = toast;
    this.prefix = idPrefix;
    this.cache = new Map(); // nodeId -> payload; cleared when the snapshot changes
    this.tab = 'content';
    this.tabNames = TABS;
    this.nodeId = null;
    this.extra = {};
    this.folds = {}; // what is open per Node (content sections, link groups and rows): kept across tabs and re-renders
    this.empty();
  }

  // The Set of open keys of one Node in one of this.folds' maps (`init()` when the Node has none yet);
  // the last LRU_SIZE Nodes are remembered.
  openSet(name, nodeId, init) {
    const maps = this.folds || (this.folds = {});
    const map = maps[name] || (maps[name] = new Map());
    let set = map.get(nodeId);
    if (set) map.delete(nodeId);
    else set = init();
    map.set(nodeId, set);
    if (map.size > LRU_SIZE) map.delete(map.keys().next().value);
    return set;
  }

  // A newer model: every cached answer goes, and the rows appended to the one on screen with it.
  reset() {
    this.cache.clear();
    this.extra = {};
    this.base = null;
    this.narrowed = null;
  }

  empty() {
    this.nodeId = null;
    clear(this.root, this.slot ? null : h('div', { class: 'empty' }, S.emptyDetail), this.editSlot());
  }

  editSlot() {
    return this.slot || h('div', { class: 'edit-slot', 'aria-hidden': 'true', title: S.editSlot });
  }

  cli(command) {
    return cliButton(command, this.toast);
  }

  card(title, command, ...body) {
    return card({ title, command, onCopied: this.toast }, ...body);
  }

  // A table that scrolls sideways inside its card instead of being cut off by it.
  table(headers, rows, numeric) {
    return h('div', { class: 'tscroll' }, table(headers, rows, numeric));
  }

  // "This list is incomplete" with the broken Nodes and the detached or broken Edges behind it.
  incompleteNote(found, neighbors, text) {
    if (!found) return null;
    const I = S.incomplete;
    const end = (id) => (id ? this.nodeLink(neighbors[id], id) : h('span', null, '?'));
    const rows = [
      ...found.nodes.map((node) => h('li', null, h('span', { class: 'pill err' }, I.node), ' ',
        h('button', { type: 'button', class: 'link', onclick: () => this.onNavigate(node.id) },
          h('span', { class: 'key' }, node.key || node.id), node.title ? ` ${node.title}` : ''))),
      ...found.edges.map((edge) => h('li', null,
        h('span', { class: 'pill err' }, edge.state === 'broken' ? I.brokenEdge : I.detached), ' ',
        edge.type ? [h('code', null, edge.type), ' '] : null, end(edge.from), ' → ', end(edge.to),
        edge.state === 'broken' ? [' ', h('code', { class: 'path' }, edge.path)]
          : h('span', { class: 'note' }, ` · ${S.broken.detached[edge.reason] || edge.reason}`))),
    ];
    return h('div', { class: 'incomplete', role: 'note' }, h('strong', null, I.title), ' ', text,
      h('ul', { class: 'plain' }, rows.slice(0, INCOMPLETE_SHOWN),
        rows.length > INCOMPLETE_SHOWN ? h('li', { class: 'note' }, I.more(rows.length - INCOMPLETE_SHOWN)) : null));
  }

  nodeLink(node, fallbackId) {
    if (!node) return h('code', null, fallbackId);
    return h('button', { type: 'button', class: 'link', onclick: () => this.onNavigate(node.id) },
      h('span', { class: 'dot', style: { background: layerVar(node.layer) }, 'aria-hidden': 'true' }),
      h('span', { class: 'key' }, node.key), ' ', node.title);
  }

  async load(key, fetcher = () => api(`/api/nodes/${encodeURIComponent(key)}`)) {
    if (this.cache.has(key)) {
      const hit = this.cache.get(key);
      this.cache.delete(key);
      this.cache.set(key, hit);
      return hit;
    }
    const payload = await fetcher();
    this.cache.set(key, payload);
    if (this.cache.size > LRU_SIZE) this.cache.delete(this.cache.keys().next().value);
    return payload;
  }

  // A broken Edge, View or Artifact record, read by its file (they have no ID route).
  showBroken(path, tab) {
    return this.show(`path:${path}`, tab, () => api('/api/broken', { params: { path } }));
  }

  // `file`: the path of the file this opening came through (a row of a file's screen); the Code
  // tab marks its rows. Every opening sets it anew, so the mark never outlives the pick that asked
  // for it: another Node, or the same Node opened another way, shows none.
  async show(nodeId, tab, fetcher, { file = null } = {}) {
    if (this.nodeId !== nodeId) this.base = null; // another Node: the pages appended to this one are dropped
    this.nodeId = nodeId;
    this.fetcher = fetcher; // a page of another model reads the Node again the same way (reloadNode)
    this.found = file ? { path: file, shown: false } : null;
    this.error = null; // why the read of this record failed, for the page (a Node that is gone leaves the recent list)
    if (tab) this.tab = tab;
    // Keyboard users who act inside the panel keep their place: focus returns to the active tab.
    this.restoreFocus = this.restoreFocus || this.root.contains(document.activeElement);
    clear(this.root, h('div', { class: 'loading', role: 'status' }, S.status.loading));
    let payload;
    try {
      payload = await this.load(nodeId, fetcher);
    } catch (error) {
      if (this.nodeId === nodeId) {
        this.error = error;
        // Nothing is framed, so the tab bar does not take the keyboard: [Try again] does when the keyboard was
        // to come here, and a later Node is not given it for this one (`restoreFocus` is reset only by frame()).
        const keyboard = this.restoreFocus;
        this.restoreFocus = false;
        const retry = h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => this.show(nodeId, tab, fetcher, { file }) }, S.retry);
        clear(this.root, this.errorBox(error), retry);
        if (keyboard) retry.focus();
      }
      return;
    }
    if (this.nodeId !== nodeId) return;
    // The same cached answer again (the same Node opened again) keeps its appended rows; any other starts a working copy.
    if (payload !== this.base) {
      this.base = payload;
      this.payload = workingCopy(payload);
      this.narrowed = null; // the impact tab's changedPath answer
    }
    this.render();
  }

  // A page came from another model than the answer on screen: drop what is cached and read the Node again.
  reloadNode() {
    const { nodeId, tab, fetcher } = this;
    this.reset();
    return this.show(nodeId, tab, fetcher);
  }

  // "Show more (shown / total)" under a list that `holder` (the detail answer's working copy, or the impact
  // tab's narrowed answer) carries in part, else null. A click asks for the next page of
  // /api/nodes/{id}/list (`params`: the changedPath of a narrowed answer), appends it and draws the tab
  // again; the keyboard goes on from the first new row. While it loads the button is off, also when the tab
  // is drawn again meanwhile (the page on its way is kept per holder and list, not on the button); a failure
  // shows the error with [Try again] for the same page. A page of another model reads the Node again
  // instead, and a page that does not start at the rows held now is dropped.
  moreRows(kind, holder = this.payload, params = {}) {
    const { shown, total } = listFacts(holder, kind);
    if (shown >= total) return null;
    const label = S.detailMore.label(shown, total);
    const paging = this.paging || (this.paging = new WeakMap());
    if (!paging.has(holder)) paging.set(holder, new Map());
    const loading = paging.get(holder); // list -> {offset, view}: the page on its way and the latest "Show more" drawn
    const failed = h('div', { class: 'morefail' });
    const button = h('button', { type: 'button', class: 'small', 'data-more': kind }, label);
    const nodeId = this.nodeId;
    const working = this.payload;
    const tab = this.tab; // the tab this list is drawn in: a page that comes after the person left it is only kept
    const live = () => this.nodeId === nodeId && this.payload === working && (holder === working || holder === this.narrowed);
    const busy = (view, on) => {
      view.button.disabled = on;
      view.button.textContent = on ? S.status.loading : label;
    };
    const load = async (offset) => {
      if (loading.has(kind)) return;
      const keyboard = this.root.contains(document.activeElement);
      const pending = { offset, view: { button, failed } };
      loading.set(kind, pending);
      busy(pending.view, true);
      clear(failed);
      let page;
      try {
        page = await api(`/api/nodes/${encodeURIComponent(nodeId)}/list`, { params: { kind, offset, ...params } });
      } catch (error) {
        const { view } = pending; // the "Show more" drawn last
        if (!live() || !view.button.isConnected) return;
        busy(view, false);
        const retry = h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => load(offset) }, S.retry);
        clear(view.failed, this.errorBox(error), retry);
        if (keyboard) retry.focus();
        return;
      } finally {
        loading.delete(kind);
      }
      if (!live()) return;
      if (page.result.broken || page.gui.snapshotHash !== working.gui.snapshotHash) {
        this.restoreFocus = this.restoreFocus || keyboard;
        this.reloadNode();
        return;
      }
      if (page.result.offset !== listRows(holder, kind).length) { // not the next page of the rows held now
        if (this.tab === tab) this.renderTab();
        return;
      }
      const rows = appendPage(holder, kind, page);
      if (kind === 'edges' && rows.length) this.openEdgeGroups(rows[0]);
      // Another tab is on screen (the person moved on, and may be typing there): it is not drawn again, and the
      // rows appear when the person comes back to this list's tab.
      if (this.tab !== tab) return;
      // The impact tab is drawn again with its changedPath field: what is typed there stays, and so does the keyboard.
      const field = tab === 'impact' ? this.panel.querySelector('form input') : null;
      const typing = Boolean(field) && document.activeElement === field;
      if (field) this.typedPaths = { nodeId, text: field.value };
      this.renderTab();
      if (typing) {
        const again = this.panel.querySelector('form input');
        if (again) again.focus();
        return;
      }
      if (keyboard) this.focusRow(kind, rows[0]); // the button went with the old rows: the keyboard goes on from the new ones
    };
    const pending = loading.get(kind);
    if (pending) {
      pending.view = { button, failed };
      busy(pending.view, true);
    }
    button.addEventListener('click', () => load(shown));
    return h('div', { class: 'morerows' }, button, failed);
  }

  // The links tab opens the groups that hold a new Edge, so the keyboard can go on from it.
  openEdgeGroups(edge) {
    const open = this.openSet('links', this.nodeId, () => new Set());
    if (edge.to === this.nodeId) open.add(`group:in:${edge.type}`);
    if (edge.from === this.nodeId) open.add(`group:out:${edge.type}`);
  }

  // The keyboard goes to the first new row, or to the list's "Show more" when that row cannot be found.
  focusRow(kind, row) {
    const key = row ? rowKey(kind, row) : null;
    let target = null;
    for (const el of this.panel.querySelectorAll('[data-row]')) {
      if (el.dataset.row === key) { target = el; break; }
    }
    if (!target) target = this.panel.querySelector(`button[data-more=${kind}]`);
    if (!target) return;
    if (!['BUTTON', 'A', 'INPUT'].includes(target.tagName)) target.setAttribute('tabindex', '-1');
    target.focus();
  }

  errorBox(error) {
    return errorBox(error);
  }


  render() {
    if (this.payload.result.broken) return this.renderBroken();
    const { node } = this.payload.result;
    const header = h('div', { class: 'nodehead' },
      h('div', { class: 'meta' },
        h('span', { class: 'pill layer', style: { '--c': layerVar(node.layer), '--ct': layerTextVar(node.layer) } }, node.layer),
        h('code', null, node.key), h('span', null, node.type),
        h('span', { class: `pill lc-${node.lifecycle}` }, node.lifecycle),
        this.payload.gui.standing === 'estimate' ? h('span', { class: 'pill estimate', title: S.estimateTitle(this.payload.gui.openInferred || []) }, S.estimate) : null, h('span', null, S.revisionShort(node.revision))),
      h('h2', null, node.title),
      this.nodeBrief(node),
      this.headFacts(),
      h('div', { class: 'meta' }, h('code', { class: 'hash', title: node.id }, node.id),
        verificationBadges(this.payload.gui && this.payload.gui.verification),
        lagBadge(this.payload.gui && this.payload.gui.designLag)));
    this.frame(header, TABS, 'tab_', (name) => S.tabs[name], node.layer);
  }

  // The summary line under the title (brief()); one taken from the description says so.
  nodeBrief(node) {
    const said = brief(node);
    if (!said.text) return null;
    const derived = said.source === 'description';
    return h('p', { class: `nodesum${derived ? ' derived' : ''}` }, said.text,
      derived ? [' ', h('small', { class: 'src', title: S.fold.fromDescriptionTitle }, S.fold.fromDescription)] : null);
  }

  // One line of counts under the summary; each opens the tab that lists them. A count the payload
  // has no data for is left out.
  headFacts() {
    const { node, edges, impact, references } = this.payload.result;
    const F = S.fold;
    const facts = [];
    if (node.content && typeof node.content === 'object') facts.push(['content', F.sections(foldKeys(node.content).length)]);
    if (Array.isArray(edges)) {
      const sides = listFacts(this.payload, 'edges');
      facts.push(['links', F.links(sides.in ? sides.in.total : edges.filter((e) => e.to === node.id).length,
        sides.out ? sides.out.total : edges.filter((e) => e.from === node.id).length)]);
    }
    if (Array.isArray(impact)) facts.push(['impact', F.impact(listFacts(this.payload, 'impact').total)]);
    if (references && Array.isArray(references.references)) facts.push(['refs', F.refs(listFacts(this.payload, 'references').total)]);
    if (!facts.length) return null;
    return h('div', { class: 'nodefacts', role: 'group', 'aria-label': F.facts }, facts.map(([tab, text]) =>
      h('button', { type: 'button', class: 'fact', 'data-tab': tab, 'aria-controls': `${this.prefix}tabpanel`, onclick: () => this.switchTab(tab) }, text)));
  }

  // A broken record: what Core could read of it, never a repair. The GUI writes no model record; the
  // fixing commands are copyable CLI lines.
  renderBroken() {
    const entry = this.payload.result.broken;
    const hint = entry.hint || {};
    const header = h('div', { class: 'nodehead broken' },
      h('div', { class: 'meta' },
        h('span', { class: 'pill err' }, S.broken.label),
        /^L[0-6]$/.test(hint.layer) ? h('span', { class: 'pill layer', style: { '--c': layerVar(hint.layer), '--ct': layerTextVar(hint.layer) } }, hint.layer) : null,
        h('span', null, S.broken.entity[entry.entity] || entry.entity),
        hint.key ? h('code', null, hint.key) : null, hint.type ? h('span', null, hint.type) : null,
        h('span', { class: 'badge plain err' }, S.broken.cause[entry.cause] || entry.cause)),
      h('h2', null, brokenTitle(entry, this.payload.gui.neighbors) || S.broken.noTitle),
      h('div', { class: 'meta' }, h('code', { class: 'hash', title: entry.id }, entry.id), h('code', { class: 'path' }, entry.path)),
      entry.idSource === 'filename' ? h('p', { class: 'note' }, S.broken.idFromFile) : null);
    const names = entry.entity === 'node' ? BROKEN_TABS : BROKEN_TABS.filter((name) => name !== 'links');
    this.frame(header, names, 'btab_', (name) => (name === 'record' ? S.broken.record : S.tabs[name]), null);
  }

  // Header, tab bar and the active tab's pane; `method` prefixes the tab render methods. The
  // Node's layer colours the header bar, section marks and list markers (a broken record: red).
  frame(header, names, method, label, layer) {
    this.tabNames = names;
    this.method = method;
    if (!names.includes(this.tab)) this.tab = names[0];
    const tabs = h('div', { class: 'tabs', role: 'tablist', 'aria-label': S.detailLabel }, names.map((name) =>
      h('button', { type: 'button', role: 'tab', id: `${this.prefix}tab-${name}`, 'aria-selected': String(name === this.tab),
        'aria-controls': `${this.prefix}tabpanel`, tabindex: name === this.tab ? '0' : '-1', class: name === this.tab ? 'on' : null,
        onclick: () => this.switchTab(name), onkeydown: (event) => this.tabKeys(event, name) }, label(name))));
    this.panel = h('div', { class: 'pane', id: `${this.prefix}tabpanel`, role: 'tabpanel', 'aria-labelledby': `${this.prefix}tab-${this.tab}`, tabindex: '0' });
    const body = h('div', { class: 'scroll nodebody' }, this.panel);
    const tone = layer ? { '--lc': layerVar(layer), '--lc-text': layerTextVar(layer), '--lc-soft': layerSoftVar(layer) }
      : { '--lc': 'var(--status-err)', '--lc-text': 'var(--status-err-text)', '--lc-soft': 'var(--status-err-soft)' };
    for (const el of [header, body]) for (const [name, value] of Object.entries(tone)) el.style.setProperty(name, value);
    clear(this.root, header, tabs, body, this.editSlot());
    this.renderTab();
    if (this.restoreFocus) {
      this.restoreFocus = false;
      this.root.querySelector(`#${this.prefix}tab-${this.tab}`).focus();
    }
  }

  tabKeys(event, name) {
    const names = this.tabNames;
    const index = names.indexOf(name);
    const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: names.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = names[(next + names.length) % names.length];
    this.switchTab(target);
    this.root.querySelector(`#${this.prefix}tab-${target}`).focus();
  }

  switchTab(name) {
    this.tab = name;
    for (const button of this.root.querySelectorAll('[role=tab]')) {
      const on = button.id === `${this.prefix}tab-${name}`;
      button.setAttribute('aria-selected', String(on));
      button.tabIndex = on ? 0 : -1;
      button.classList.toggle('on', on);
    }
    this.panel.setAttribute('aria-labelledby', `${this.prefix}tab-${name}`);
    this.renderTab();
  }

  renderTab() {
    const pane = this.panel;
    try {
      clear(pane, this[`${this.method}${this.tab}`]());
    } catch (error) {
      clear(pane, this.errorBox(error));
    }
  }

  // Returns a placeholder at once and swaps in the rendered result when the request settles.
  lazy(key, loader, render) {
    const holder = h('div', { class: 'loading', role: 'status' }, S.status.loading);
    const nodeId = this.nodeId;
    const cacheKey = `${nodeId}:${key}`;
    const done = (value) => {
      if (this.nodeId === nodeId && holder.isConnected) holder.replaceWith(render(value));
    };
    if (this.extra[cacheKey]) {
      queueMicrotask(() => done(this.extra[cacheKey]));
    } else {
      loader().then((value) => { this.extra[cacheKey] = value; done(value); })
        .catch((error) => holder.isConnected && holder.replaceWith(this.errorBox(error)));
    }
    return holder;
  }

  tab_content() {
    const { node, contentSchema, references } = this.payload.result;
    const cli = this.payload.gui.cli;
    const refs = references.references;
    const byEntity = listFacts(this.payload, 'references').byEntity; // every slot, not only the rows carried
    const count = (entity) => (byEntity ? byEntity[entity] : refs.filter((r) => r.entity === entity).length);
    const schema = contentSchema.contentValidation;
    const schemaText = () => (schema.status === 'unverified'
      ? h('span', { class: 'badge warn plain' }, S.schemaUnavailable)
      : h('span', null, `${schema.status} · ${(schema.contract && schema.contract.schemaId) || ''}`));
    // The summary is the header's; schema errors stay in sight; the record's hash, schema and slots fold away.
    return [
      contentSchema.errors.length ? h('ul', { class: 'errors' }, contentSchema.errors.map((e) => h('li', null, e))) : null,
      this.contentCard(node.content, cli.node),
      h('details', { class: 'recinfo' }, h('summary', null, S.fold.recordInfo, ' ', h('span', { class: 'note' }, schemaText())),
        h('dl', { class: 'kv' },
          h('dt', null, S.hash), h('dd', null, h('code', { title: node.hash }, short(node.hash, 12))),
          h('dt', null, S.contentSchema), h('dd', null, schemaText()),
          h('dt', null, S.referenceSlots), h('dd', null, S.referencesShort(count('edge'), count('view'), count('artifact'))))),
    ];
  }

  // The structured view folds each section (renderContent fold); which are open is kept per Node.
  // "Expand all" opens every section, "Collapse all" closes them (shown when there are two or more).
  contentCard(content, command) {
    const holder = h('div', { class: 'contentview' });
    const buttons = {};
    const sections = foldKeys(content);
    const open = this.openSet('content', this.nodeId, () => foldDefault(content));
    const allOpen = () => sections.every((key) => open.has(key));
    const all = h('button', { type: 'button', class: 'small foldall', onclick: () => {
      const opening = !allOpen();
      open.clear();
      if (opening) sections.forEach((key) => open.add(key));
      show('structured');
    } });
    const onToggle = (key, on) => {
      if (on) open.add(key); else open.delete(key);
      all.textContent = allOpen() ? S.fold.collapseAll : S.fold.expandAll;
    };
    const show = (mode) => {
      contentMode(mode);
      for (const [name, button] of Object.entries(buttons)) button.setAttribute('aria-pressed', String(name === mode));
      all.hidden = mode === 'json' || sections.length < 2;
      all.textContent = allOpen() ? S.fold.collapseAll : S.fold.expandAll;
      clear(holder, mode === 'json' ? h('pre', { class: 'json', tabindex: '0' }, JSON.stringify(content, null, 2))
        : renderContent(content, { fold: true, open, onToggle }));
    };
    for (const mode of ['structured', 'json']) {
      buttons[mode] = h('button', { type: 'button', onclick: () => show(mode) }, S.contentView[mode]);
    }
    const toggle = h('div', { class: 'seg small', role: 'group', 'aria-label': S.contentView.label }, Object.values(buttons));
    show(contentMode());
    return h('section', { class: 'card' }, h('h4', null, h('span', null, S.content), toggle, all, this.cli(command)), h('div', { class: 'body' }, holder));
  }

  // Incoming and outgoing Edges folded by type (edgeGroups); each row unfolds to the neighbour's brief
  // (gui.neighborSummaries) and its open button. What is open is kept per Node.
  tab_links() {
    const { node, edges } = this.payload.result;
    const { neighbors, suggestedNeighbors, cli } = this.payload.gui;
    // Counts and groups are of every Edge (gui.lists.edges); the rows are those carried and appended so far.
    const facts = listFacts(this.payload, 'edges');
    const sides = [['in', edges.filter((e) => e.to === node.id)], ['out', edges.filter((e) => e.from === node.id)]]
      .map(([side, list]) => ({ side, list, groups: sideGroups(list, facts[side] ? facts[side].types : null),
        total: facts[side] ? facts[side].total : list.length }));
    const open = this.openSet('links', node.id, () => new Set(sides.flatMap(({ side, groups, total }) => (total <= LINKS_OPEN
      ? groups.map((g) => `group:${side}:${g.type}`) : []))));
    const section = (title, { side, groups, total }, end) => this.card(`${title} ${total}`, cli.edges,
      groups.length ? groups.map((g) => this.linkGroup(g, side, end, open)) : h('p', { class: 'note' }, S.none));
    const left = incompleteFor(this.payload.gui.incompleteRecords, node.id);
    const suggested = listFacts(this.payload, 'suggestedNeighbors');
    return [
      this.incompleteNote(left, neighbors, left ? S.incomplete.links(left.edges.length) : ''),
      section(S.incoming, sides[0], 'from'),
      section(S.outgoing, sides[1], 'to'),
      this.moreRows('edges'),
      this.card(`${S.suggestedNeighbors} ${suggested.total}`, null,
        h('p', { class: 'note' }, S.suggestedNote),
        suggestedNeighbors.length ? h('ul', { class: 'plain' }, suggestedNeighbors.map((n) => h('li', null, this.marked(this.nodeLink(n), 'suggestedNeighbors', n))))
          : h('p', { class: 'note' }, S.none),
        this.moreRows('suggestedNeighbors')),
    ];
  }

  // One Edge type of one side as <details>: the type and its count (`shown/total` while later pages hold
  // some of its Edges), then a row per Edge.
  linkGroup(group, side, end, open) {
    const key = `group:${side}:${group.type}`;
    const total = group.total === undefined ? group.edges.length : group.total;
    const count = group.edges.length < total ? `${group.edges.length}/${total}` : String(total);
    const el = h('details', { class: 'lgroup', 'data-type': group.type },
      h('summary', null, h('code', null, group.type), h('span', { class: 'count' }, count)),
      h('ul', { class: 'lrows' }, group.edges.map((edge) => this.linkRow(edge, edge[end], side, open))),
      group.edges.length ? null : h('p', { class: 'note' }, S.detailMore.later));
    if (open.has(key)) el.open = true;
    el.addEventListener('toggle', () => { if (el.open) open.add(key); else open.delete(key); });
    return el;
  }

  // A neighbour: its key and title with the Edge's status; unfolded, its brief and a button that opens
  // it. An end that is not a readable Node shows its ID alone.
  linkRow(edge, otherId, side, open) {
    const other = this.payload.gui.neighbors[otherId];
    const status = h('span', { class: `st st-${edge.status}` }, edge.status);
    if (!other) return h('li', { class: 'lrow', 'data-row': rowKey('edges', edge) }, h('code', null, otherId), ' ', status);
    const key = `row:${side}:${edge.id}`;
    const id = `${this.prefix}lnk-${side}-${edge.id}`;
    const shown = open.has(key);
    const more = h('div', { class: 'lmore', id, hidden: !shown });
    const fill = () => {
      const text = (this.payload.gui.neighborSummaries || {})[otherId];
      clear(more, h('p', { class: text ? 'lbrief' : 'note' }, text || S.fold.noBrief),
        h('button', { type: 'button', class: 'small', onclick: () => this.onNavigate(other.id) }, S.fold.open));
    };
    const head = h('button', { type: 'button', class: 'lhead', 'aria-expanded': String(shown), 'aria-controls': id, 'data-row': rowKey('edges', edge),
      title: shown ? S.fold.collapse : S.fold.expand, onclick: () => {
        const now = !open.has(key);
        if (now) open.add(key); else open.delete(key);
        head.setAttribute('aria-expanded', String(now));
        head.title = now ? S.fold.collapse : S.fold.expand;
        more.hidden = !now;
        if (now && !more.childElementCount) fill();
      } },
    h('span', { class: 'dot', style: { background: layerVar(other.layer) }, 'aria-hidden': 'true' }),
    h('span', { class: 'key' }, other.key), h('span', { class: 'ltitle' }, other.title), status);
    if (shown) fill();
    return h('li', { class: 'lrow' }, head, more);
  }

  // A row's element on the page carries its list and key (`data-row`), so the keyboard can be put on it.
  marked(el, kind, row) {
    el.setAttribute('data-row', rowKey(kind, row));
    return el;
  }

  // The candidates as a plain table: a row has nothing to unfold, so it has no expander.
  impactTable(items, neighbors) {
    if (!items.length) return h('p', { class: 'note' }, S.none);
    return this.table([S.depth, 'Node', S.via], items.map((i) => [String(i.depth), this.marked(this.nodeLink(neighbors[i.nodeId], i.nodeId), 'impact', i),
      h('span', { class: 'hash' }, S.viaEdges(i.viaEdgeIds.length))]), [0]);
  }

  // The impact card of one answer (`holder`: the detail answer, or the narrowed one of a changedPath): its
  // own total and CLI command in the header (a changedPath answer shows the narrowed count and
  // `--changed-path`), what the traversal left out, and "Show more" while later pages hold candidates.
  impactCard(holder, command, params = {}) {
    const { gui } = holder;
    const left = incompleteFor(gui.incompleteRecords);
    return this.card(`${S.tabs.impact} ${listFacts(holder, 'impact').total}`, command,
      this.incompleteNote(left, gui.neighbors, left ? S.incomplete.impact : ''), this.impactTable(holder.result.impact, gui.neighbors),
      this.moreRows('impact', holder, params));
  }

  // The narrowed answer stays while this Node is on screen, with the pages appended to it.
  tab_impact() {
    const narrowed = this.narrowed;
    const typed = this.typedPaths && this.typedPaths.nodeId === this.nodeId ? this.typedPaths.text : null;
    this.typedPaths = null;
    const shownCard = () => (this.narrowed
      ? this.impactCard(this.narrowed, this.narrowed.gui.cli, { changedPath: this.narrowed.paths })
      : this.impactCard(this.payload, this.payload.gui.cli.impact));
    const results = h('div', null, shownCard());
    const input = h('input', { type: 'text', placeholder: S.changedPath, 'aria-label': S.changedPath, class: 'grow',
      value: typed !== null ? typed : narrowed ? narrowed.paths.join(' ') : null });
    const form = h('form', { class: 'inline', onsubmit: async (event) => {
      event.preventDefault();
      const nodeId = this.nodeId;
      const working = this.payload;
      const paths = input.value.split(/[\s,]+/).filter(Boolean);
      try {
        const payload = await api(`/api/nodes/${encodeURIComponent(nodeId)}/impact`, { params: { changedPath: paths } });
        if (this.nodeId !== nodeId || this.payload !== working || !results.isConnected) return;
        if (payload.gui.snapshotHash !== working.gui.snapshotHash) { // the model moved: the Node is read again first,
          this.typedPaths = { nodeId, text: input.value }; // and the paths typed stay in the field to send again
          this.reloadNode();
          return;
        }
        this.narrowed = paths.length ? { result: { impact: payload.result }, gui: payload.gui, paths } : null;
        clear(results, shownCard());
      } catch (error) {
        if (results.isConnected) clear(results, this.errorBox(error));
      }
    } }, input, h('button', { type: 'submit' }, S.apply));
    return [h('p', { class: 'note' }, S.impactIntro), form, results];
  }

  tab_code() {
    const nodeId = this.nodeId;
    return this.lazy('code', () => api(`/api/nodes/${encodeURIComponent(nodeId)}/code-targets`), (payload) => {
      const missing = unavailable(payload, 'codeTargets');
      if (missing) {
        return h('div', null, this.card(S.tabs.code, payload.gui.cli.validate || null,
          h('p', { class: 'note strong' }, S.codeUnavailable), this.errorBox(missing)));
      }
      const { codeTargets, testRuns } = payload.result;
      const targets = codeTargets.targets;
      const node = this.payload.result.node;
      // The file the Node was opened from, read when the rows are drawn: an answer that comes after
      // another opening finds no file to mark. File level only: the row is marked, nothing inside the file.
      // The two paths are compared composed (NFC): a path can come composed, and the model keeps
      // it as the file system gave it (decomposed for a Korean name on macOS).
      const found = this.found;
      const wanted = found ? String(found.path).normalize('NFC') : null;
      const hit = (t) => String(t.path).normalize('NFC') === wanted;
      const body = targets.length ? h('ul', { class: 'targets' }, targets.map((t) => h('li', { class: hit(t) ? 'found' : null },
        h('code', { class: 'path' }, t.path),
        h('div', { class: 'meta' },
          hit(t) ? h('span', { class: 'pill found', title: S.codeFoundTitle }, S.codeFound) : null,
          h('span', { class: `rel rel-${t.relation}` }, t.relation),
          // A suggested binding (for example a Scanner draft) is proposed, not a confirmed link.
          t.status && t.status !== 'confirmed' ? h('span', { class: `st st-${t.status}`, title: S.bindingSuggestedTitle }, S.bindingSuggested) : null,
          t.unit ? h('span', null, `${t.unit.kind} ${t.unit.name}`) : null,
          t.unitState ? h('span', { class: `pill unit-${t.unitState}` }, S.unitState[t.unitState]) : null,
          h('span', { class: `pill ev-${t.evidence.level}` }, t.evidence.level),
          h('span', null, t.evidence.observation.state),
          t.match ? h('span', null, S.matchLabel(t.match)) : null),
        this.bindingLine(node, t.nodePath, t.reason)))) : h('p', { class: 'note' }, S.noLinks);
      // Once the rows are on the page (lazy() puts them there when this returns), the first marked row
      // is brought into sight; coming back to the tab does not scroll again.
      const first = found && !found.shown ? body.querySelector('li.found') : null;
      if (first) {
        queueMicrotask(() => {
          found.shown = true;
          first.scrollIntoView({ block: 'center' });
        });
      }
      const related = codeTargets.related || [];
      const relatedBody = related.length ? h('ul', { class: 'targets' }, related.map((r) => h('li', null,
        h('code', { class: 'path' }, r.path),
        h('div', { class: 'meta' },
          h('span', null, `${S.importsLabel} ${r.imports.join(', ')}`),
          r.artifactId ? null : h('span', { class: 'pill' }, S.unregistered))))) : h('p', { class: 'note' }, S.none);
      const runs = testRuns.items;
      const runBody = runs.length ? h('ul', { class: 'targets' }, runs.slice(0, 5).map((r) => h('li', null,
        h('div', { class: 'meta' },
          h('span', { class: `badge plain ${runTone(r.record.outcome)}` }, r.record.outcome),
          h('span', { class: `pill ${r.freshness === 'current' ? 'ev-observed' : ''}` }, r.freshness),
          h('span', { class: 'time' }, localTime(r.record.request.finishedAt))),
        h('code', { class: 'path' }, r.record.request.command.argv.join(' ')))))
        : h('p', { class: 'note' }, S.noRuns);
      return h('div', null, h('p', { class: 'note strong' }, S.codeNote),
        this.card(`${S.tabs.code} ${targets.length}`, payload.gui.cli.codeTargets, body),
        targets.length ? this.card(`${S.relatedFiles} ${related.length}`, payload.gui.cli.codeTargets,
          h('p', { class: 'note' }, S.relatedNote), relatedBody) : null,
        this.card(S.testRuns, payload.gui.cli.testRuns, h('p', { class: 'note' }, S.sessionReported), runBody));
    });
  }

  // Which part of the Node a file binding is for, and why it was made: a binding with a nodePath
  // (one step, the states, …) must not read like a binding to the whole Node.
  bindingLine(node, nodePath, reason) {
    const target = bindingTarget(node, nodePath);
    return h('div', { class: 'bindto' },
      h('span', { class: 'note' }, `${S.bindTo} `),
      target ? [h('code', null, target.path), target.label ? h('span', null, ` ${target.label}`) : null] : h('span', null, S.wholeNode),
      reason ? h('span', { class: 'note' }, ` · ${reason}`) : null);
  }

  tab_refs() {
    const { node, references, views, artifacts } = this.payload.result;
    const cli = this.payload.gui.cli;
    const own = (a) => a.bindings.filter((b) => b.nodeId === this.nodeId);
    // Titles count every row (gui.lists); the cards list the rows carried and appended, then "Show more".
    const [slots, shownViews, files] = ['references', 'views', 'artifacts'].map((kind) => listFacts(this.payload, kind));
    const bindings = files.bindings !== undefined ? files.bindings : artifacts.reduce((n, a) => n + own(a).length, 0);
    return [
      this.card(`${S.referenceSlots} ${slots.total}`, cli.references,
        references.references.length ? this.table(['entity', 'target', 'path', 'rev'], references.references.map((r) =>
          [r.entity, this.marked(h('code', null, r.targetId), 'references', r), h('code', null, r.path), String(r.revision)]), [3]) : h('p', { class: 'note' }, S.none),
        this.moreRows('references')),
      this.card(`${S.viewDocsTitle} ${shownViews.total}`, cli.views,
        views.length ? h('ul', { class: 'plain' }, views.map((v) => h('li', { 'data-row': rowKey('views', v) }, h('code', null, v.id), ' ', v.title)))
          : h('p', { class: 'note' }, S.none),
        this.moreRows('views')),
      // Files here, bindings (reference slots) on the content tab: one file can hold several bindings.
      card({ title: `${S.artifactFiles} ${files.total}`, sub: bindings !== files.total ? S.artifactBindings(bindings) : null,
        command: cli.artifacts, onCopied: this.toast },
      artifacts.length ? h('ul', { class: 'plain filelist' }, artifacts.map((a) => h('li', { 'data-row': rowKey('artifacts', a) }, h('code', { class: 'path' }, a.path),
        own(a).map((b) => h('div', { class: 'meta' },
          h('span', { class: `rel rel-${b.relation}` }, b.relation),
          b.status && b.status !== 'confirmed' ? h('span', { class: `st st-${b.status}`, title: S.bindingSuggestedTitle }, S.bindingSuggested) : null,
          this.bindingLine(node, b.nodePath, null)))))) : h('p', { class: 'note' }, S.none),
      this.moreRows('artifacts')),
    ];
  }

  // Where the Node came from, when the server was started with a bulk-input ledger.
  tab_source() {
    const nodeId = this.nodeId;
    return this.lazy('source', () => api(`/api/bulk/nodes/${encodeURIComponent(nodeId)}`),
      (payload) => h('div', null, renderSource(payload, { card: (title, command, ...body) => this.card(title, command, ...body) })));
  }

  tab_history() {
    return this.historyTab({ node: this.nodeId }, { entity: 'node', target: this.nodeId });
  }

  // `params` select the changes (/api/history), `diff` the record each change's diff is narrowed to.
  // The first page loads with the tab; "show more" asks for the next page (limit/offset) until the
  // oldest ChangeSet, the one that created the record, is listed. Loaded pages stay when the tab is
  // left and opened again.
  historyTab(params, diff) {
    const page = (offset) => api('/api/history', { params: { ...params, limit: HISTORY_PAGE, offset } });
    const first = async () => {
      const state = historyState();
      addHistoryPage(state, await page(0));
      return state;
    };
    return this.lazy('history', first, (state) => {
      if (!state.items.length) return this.card(S.history, state.cli, h('p', { class: 'note' }, S.noHistory));
      const nodeId = this.nodeId;
      const list = h('div', { class: 'history' }, state.items.map((item) => this.historyRow(item, diff)));
      const status = h('span', { class: 'note', role: 'status' });
      const failed = h('div');
      const more = h('button', { type: 'button', class: 'small', onclick: async () => {
        more.disabled = true;
        more.textContent = S.status.loading;
        clear(failed);
        try {
          const fresh = addHistoryPage(state, await page(state.offset));
          if (this.nodeId !== nodeId || !list.isConnected) return;
          const rows = fresh.map((item) => this.historyRow(item, diff));
          list.append(...rows);
          update();
          if (rows.length) rows[0].querySelector('.hhead').focus(); // keyboard users go on from the first new row
        } catch (error) {
          if (!list.isConnected) return;
          clear(failed, this.errorBox(error));
          update();
        }
      } });
      let command = state.cli; // the command in the card's header
      const box = this.card('', command, list, h('div', { class: 'hmore' }, status, more), failed);
      const title = box.querySelector('h4 > span');
      const update = () => {
        const left = historyRemaining(state);
        const short = historyCommandShort(state);
        title.textContent = `${S.history} ${state.total}`;
        status.textContent = short ? `${S.hist.shown(state.items.length, state.total)} · ${S.hist.commandPrints(short)}`
          : S.hist.shown(state.items.length, state.total);
        // The header command prints the rows on screen: "show more" brought a page, so it changed.
        if (state.cli !== command) {
          command = state.cli;
          box.querySelector('h4 > button.cli').replaceWith(this.cli(command));
        }
        more.disabled = false;
        more.hidden = !left;
        more.textContent = S.hist.more(left);
      };
      update();
      return box;
    });
  }

  // One ChangeSet of a history: a head line and, unfolded, its trace summary (why it is in this
  // history, the reason, who approved it when and why approval was needed, what it did) and the
  // before/after of this record. Every row has that summary, so every row can be unfolded.
  historyRow(item, target = { entity: 'node', target: this.nodeId }) {
    const id = `${this.prefix}chg-${item.changeSetId}`;
    const details = h('div', { class: 'trace', id, hidden: true });
    const reason = item.trigger && item.trigger.reason ? item.trigger.reason : '';
    const toggle = async () => {
      details.hidden = !details.hidden;
      if (details.hidden || details.childElementCount) return;
      clear(details, h('div', { class: 'loading', role: 'status' }, S.status.loading));
      const path = `/api/history/${encodeURIComponent(item.changeSetId)}`;
      const [trace, diff] = await Promise.allSettled([api(path), api(`${path}/diff`, { params: target })]);
      clear(details,
        trace.status === 'fulfilled' ? this.traceSummary(item, trace.value) : [this.traceSummary(item, null), this.errorBox(trace.reason)],
        diff.status === 'fulfilled' ? this.diffBlock(diff.value) : this.errorBox(diff.reason));
    };
    return h('div', { class: 'hrow' },
      h('button', { type: 'button', class: 'hhead', 'aria-expanded': 'false', 'aria-controls': id, onclick: (event) => {
        toggle();
        event.currentTarget.setAttribute('aria-expanded', String(!details.hidden));
      } },
      h('span', { class: `badge plain ${item.status === 'applied' ? 'ok' : 'muted'}` }, item.status),
      h('span', { class: 'time' }, localTime(item.createdAt)),
      h('span', { class: 'reason', title: reason || null }, reason),
      h('span', { class: 'by' }, item.approval && item.approval.approvedBy ? item.approval.approvedBy : '')),
      details);
  }

  // The summary of `inspan trace` for one history row. The list item already holds the status, the
  // reason, the approval and the operations; the trace (null when it could not be read) adds why
  // approval was required, the execution state and the warnings.
  traceSummary(item, payload) {
    const H = S.hist;
    const trace = payload ? payload.result : null;
    const approval = item.approval || {};
    const requirement = trace ? approvalRequirement(trace) : null;
    const why = relevance(item.matches, H.role, H.attempt);
    const operations = operationCounts(item.operations);
    const execution = trace ? trace.executionStatus : item.executionStatus;
    const warnings = trace ? trace.warnings || [] : [];
    const row = (label, ...value) => [h('dt', null, label), h('dd', null, value)];
    return h('dl', { class: 'facts tracefacts' },
      why.length ? row(H.why, why.join(' · ')) : null,
      item.trigger && item.trigger.reason ? row(H.reason, item.trigger.reason) : null,
      row(H.approval, [approval.status || '—', approval.approvedBy, approval.approvedAt ? localTime(approval.approvedAt) : null, approval.approvedVia]
        .filter(Boolean).join(' · ')),
      item.review ? row(H.review, H.reviewState(item.review.state, item.review.record)) : null,
      requirement ? row(H.required, (requirement.required || requirement.deferred) && requirement.reasons.length
        ? h('ul', { class: 'plain reasons' }, requirement.reasons.map((reason) => h('li', null, reason.label,
          // Core's sentence stays readable under the label: it names the Nodes, layers or operations.
          reason.detail ? h('small', { class: 'core', lang: 'en' }, reason.detail) : null)))
        : requirement.required ? requirement.mode : H.notRequired(requirement.mode)) : null,
      operations.length ? row(H.operations, operations.map(([name, n]) => `${name} ${n}`).join(' · ')) : null,
      (item.impactNodeIds || []).length ? row(H.candidates, H.candidatesCount(item.impactNodeIds.length)) : null,
      execution && execution !== 'committed' ? row(H.execution, execution) : null,
      warnings.length ? row(H.warnings, h('ul', { class: 'plain' }, warnings.map((text) => h('li', null, text)))) : null,
      payload ? row(H.trace, this.cli(payload.gui.cli)) : null);
  }

  // The before/after of the record in one ChangeSet (`inspan diff`). Values wrap and scroll in their
  // own box, so a long one can be read whole; a ChangeSet that left the record itself alone says so.
  diffBlock(payload) {
    const H = S.hist;
    const diff = payload.result;
    const files = diff.files || [];
    const side = (label, value) => h('div', { class: 'dside' }, h('span', { class: 'note' }, label),
      h('pre', { class: 'dval', tabindex: '0' }, diffValue(value)));
    return h('div', { class: 'diff' },
      h('div', { class: 'dhead' }, h('strong', null, H.diff), this.cli(payload.gui.cli)),
      diff.available ? null : h('p', { class: 'note' }, diff.reason || ''),
      diff.available && !files.length ? h('p', { class: 'note' }, H.noDiff) : null,
      files.map((file) => h('div', { class: 'difffile' },
        h('div', { class: 'note' }, `${file.action} · rev ${file.beforeRevision ?? '—'} → ${file.afterRevision ?? '—'}`),
        file.available === false ? h('p', { class: 'note' }, file.reason || '') : null,
        (file.changes || []).length ? file.changes.map((c) => h('div', { class: 'dchange' },
          h('code', { class: 'path' }, c.path || '/'), side(H.before, c.before), side(H.after, c.after)))
          : file.available === false ? null : h('p', { class: 'note' }, S.none))));
  }

  tab_quality() {
    const nodeId = this.nodeId;
    return this.lazy('quality', () => api('/api/quality', { params: { node: nodeId } }), (payload) => {
      const report = payload.result;
      if (report.status === 'not_checked') {
        // Broken records: `inspan repair --check` says how to repair them. None broken (a content
        // schema error, a dangling reference): only `inspan validate` names the cause.
        const broken = report.brokenRecordCount > 0;
        const line = (label, command) => (command ? h('li', null, h('span', null, label), ' ', this.cli(command)) : null);
        return this.card(S.tabs.quality, payload.gui.cli, h('p', { class: 'note' }, S.qualityNotChecked),
          h('p', { class: 'note' }, broken ? S.qualityBroken(report.brokenRecordCount) : S.qualityInvalid),
          h('ul', { class: 'plain clis' }, broken ? [line(S.broken.cli.check, payload.gui.repairCheck), line(S.broken.cli.validate, payload.gui.validate)]
            : [line(S.broken.cli.validate, payload.gui.validate)]));
      }
      const findings = report.findings;
      return this.card(`${S.tabs.quality} ${findings.length}`, payload.gui.cli, findings.length
        ? h('ul', { class: 'findings' }, findings.map((f) => h('li', null,
          h('span', { class: `badge plain ${f.severity === 'warning' ? 'warn' : 'muted'}` }, f.severity), ' ',
          h('code', null, f.ruleId), h('div', null, f.message), f.suggestion ? h('div', { class: 'note' }, f.suggestion) : null)))
        : h('p', { class: 'note' }, S.noFindings));
    });
  }

  // --- broken record ------------------------------------------------------------------------
  btab_record() {
    const { broken: entry, raw, rawTruncated } = this.payload.result;
    const cli = this.payload.gui.cli || {};
    // Copyable `inspan repair` commands in the server's order (own, all, --check); the GUI runs none.
    const repair = this.payload.gui.repair || {};
    const others = othersToRepair(repair);
    const notes = [
      repair.state ? h('p', { class: 'note' }, S.broken.stateLabel(S.broken.state[repair.state] || repair.state)) : null,
      repair.reason ? h('p', { class: 'note' }, S.broken.noRoute(repair.reason)) : null,
      // Only a record a Proposal can rewrite keeps its outside edits that way (the server then sends `rewrite`).
      repair.droppedEdits ? h('p', { class: 'note' }, (cli.rewrite ? S.broken.dropped : S.broken.droppedOnly)(repair.droppedEdits.join(', '))) : null,
      others ? h('p', { class: 'note' }, S.broken.together(others)) : null,
    ];
    return [
      h('p', { class: 'note strong' }, S.broken.readOnly),
      this.card(`${S.broken.errors} ${entry.errors.length}`, cli.validate, entry.errors.length
        ? h('ul', { class: 'errors' }, entry.errors.map((e) => h('li', null, h('code', null, e.pointer), ' ', e.message)))
        : h('p', { class: 'note' }, S.broken.cause[entry.cause] || entry.cause)),
      this.card(S.broken.raw, null, rawTruncated ? h('p', { class: 'note' }, S.broken.rawTruncated(raw.length)) : null,
        h('pre', { class: 'json', tabindex: '0' }, raw)),
      this.card(S.broken.fix, null, ...notes, h('ul', { class: 'plain clis' }, Object.entries(cli).map(([name, command]) =>
        h('li', null, h('span', null, S.broken.cli[name] || name), ' ', this.cli(command))))),
    ];
  }

  btab_links() {
    const { broken: entry, edges = [], references = [] } = this.payload.result;
    const neighbors = this.payload.gui.neighbors || {};
    const other = (edge) => (edge.from === entry.id ? edge.to : edge.from);
    return [
      this.card(`${S.broken.detachedEdges} ${edges.length}`, null, h('p', { class: 'note' }, S.broken.detachedNote),
        edges.length ? this.table(['type', 'status', 'Node', ''], edges.map((e) => [h('code', null, e.type),
          h('span', { class: `st st-${e.status}` }, e.status), this.nodeLink(neighbors[other(e)], other(e)),
          S.broken.detached[e.detachedReason] || e.detachedReason])) : h('p', { class: 'note' }, S.none)),
      this.card(`${S.broken.references} ${references.length}`, null,
        references.length ? this.table(['entity', 'target', 'path', 'rev'], references.map((r) =>
          [r.entity, h('code', null, r.targetId), h('code', null, r.path), String(r.revision)]), [3]) : h('p', { class: 'note' }, S.none)),
    ];
  }

  btab_history() {
    const { entity, id } = this.payload.result.broken;
    return this.historyTab(entity === 'node' ? { node: id } : { entity, target: id }, { entity, target: id });
  }
}
