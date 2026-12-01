// Overview screen: the harness band, then one /api/overview call. Every figure is a Core count; a
// number that names a set of Nodes opens the list of that set in the Connections tab (find.mjs). The
// server makes that list from the same figures (/api/find, kind `ids`): this page sends the name of
// the item, never a list of IDs. A Node picked in a card opens in a drawer beside the cards.
// Every card draws CARD_ROWS rows at most, whatever the answer holds (the server cuts its answer the
// same way: gui_overview.overview_view), and a card whose rows are the first of a list ends with
// "All N ›", N being that list's total. /api/bulk (the ledger's progress, and the first rows and totals of
// the lists `documents` and `questions`) is asked for by this tab alone, once its own answer is there; the
// recent changes are the first page of the list `changes` (/api/find), asked for once the grid is drawn.
// A document, a batch and a ChangeSet open in Focus (focusLink).
import { api } from './api.mjs';
import { loadBulk } from './bulk.mjs';
import { pendingCard, pendingReview, readPending } from './pending.mjs';
import { brokenName, firstError, repairCommands, repairFor } from './broken.mjs';
import { DetailPanel } from './detail.mjs';
import { HarnessBand, changeTime } from './harness.mjs';
import { card, clear, cliButton, errorBox, h, layerTextVar, layerVar, localTime, restartButton, table } from './dom.mjs';
import { S } from './i18n.mjs';
import { askButton } from './open-items.mjs';

// The state of a recorded question, read only from what the ledger holds: its batch's state and whether it blocks.
// The ledger records no answer, so no state says "answered". `stale` is the rule of ledger.ledger_status's
// `stale_questions` warning: an applied batch whose copy still holds a blocking question (compile refuses one,
// so the copy is from before the answer). `carried`: applied with a question that blocked nothing. A row the server
// gave its `state` (ledger_sources.question_state, the same rule: open-items and the question lists) keeps it.
export function questionState(row) {
  if (row.state) return row.state;
  if (row.batchState === 'reflected') return row.blocking ? 'stale' : 'carried';
  if (row.batchState === 'withdrawn') return 'withdrawn';
  return 'open'; // not applied yet, no Proposal linked, rolled back, or a ChangeSet that is not live
}
const QUESTION_TONE = { open: 'warn', stale: 'warn', carried: 'muted', withdrawn: 'muted' };

// The keyboard is nowhere, or on a control that is hidden with its tab (the list this screen opened).
const adrift = () => {
  const el = document.activeElement;
  return !el || el === document.body || Boolean(el.closest && el.closest('[hidden]'));
};

// Rows one card draws at most (docs/gui.md: "카드마다 10행"); gui_overview.CARD_ROWS cuts the answer the same way.
export const CARD_ROWS = 10;
// The first CARD_ROWS entries of a list of the answer (none when it has none).
export const capped = (list) => (list || []).slice(0, CARD_ROWS);
const ERRORS_SHOWN = 5; // structural errors the checks card names (gui_overview.ERRORS_SHOWN); the stat counts every one

const LAYERS = ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'];

// The address of a document (`doc`, an index file ID), a batch (`batch`) or a ChangeSet (`change`) in Focus
// (source-contract.json `values.addresses`). Their IDs are of FILE_ID and ID: nothing in them needs escaping.
export const focusLink = (kind, id) => `#focus/${kind}/${id}`;

// The layer ladder: one row per layer with its Node count and the confirmed links it draws into
// other layers, split by target layer. Earlier targets ("rests on") come before later ones. Both
// bars share one scale across all rows (maxCount, maxLinks), so lengths compare between rows.
export function ladderRows(layers, flows) {
  const rows = layers.filter((l) => l.layer !== 'other').map((l) => {
    const out = flows.filter((f) => f.from === l.layer).sort((a, b) => a.to.localeCompare(b.to)).map((f) => ({ to: f.to, n: f.confirmed }));
    const back = out.filter((f) => f.to < l.layer);
    const forward = out.filter((f) => f.to > l.layer);
    const sum = (list) => list.reduce((n, f) => n + f.n, 0);
    return { layer: l.layer, count: l.count, incoming: l.incoming, back, forward, backTotal: sum(back), forwardTotal: sum(forward) };
  });
  return {
    rows,
    maxCount: Math.max(1, ...rows.map((r) => r.count)),
    maxLinks: Math.max(1, ...rows.map((r) => r.backTotal + r.forwardTotal)),
    cross: flows.reduce((n, f) => n + f.confirmed, 0),
  };
}

// The columns of the feature-traces card and each row's count per column: how many Nodes the feature rests
// on in each layer (`counts` of the answer). A layer with no Nodes and nothing counted is left out; L6 only
// shows when a feature drawn rests on another feature.
export function traceCounts(features, sizes) {
  const traced = (layer) => features.some((f) => (f.counts || {})[layer]);
  const columns = LAYERS.filter((l) => (l === 'L6' ? traced(l) : sizes[l] || traced(l)));
  const rows = features.map((f) => {
    const counts = Object.fromEntries(columns.map((l) => [l, (f.counts || {})[l] || 0]));
    return { id: f.id, counts, empty: columns.every((l) => !counts[l]) };
  });
  return { columns, rows };
}

// What the ledger cards show: an error when /api/bulk failed (a wrong or rewritten ledger/index), how to
// start the server with a ledger when it has none (`gui.unavailable`, the lists' own words), otherwise the
// progress figures and the first rows of the lists `documents` and `questions` with their totals. A list
// the server could not make (`head.unavailable`) has no total: its card says why.
export function bulkView(bulk) {
  if (!bulk) return null;
  if (bulk.error) return { error: bulk.error };
  const r = bulk.result;
  if (!r) return bulk.gui && bulk.gui.unavailable ? { unavailable: bulk.gui.unavailable } : null;
  const p = r.progress;
  const decided = p.reference + p.excluded + p.deferred;
  const pct = (n) => (p.total ? Math.round((100 * n) / p.total) : 0);
  // The bar shows reflected and decided side by side: a fully handled ledger fills it even when
  // most sections were marked reference. `handled` is their sum, so the two widths never exceed 100.
  const done = pct(p.reflected);
  const handled = pct(p.reflected + decided);
  return {
    r, p, done, decided, handled,
    decidedWidth: handled - done,
    mismatch: r.projectMismatch ? { ledger: r.ledgerProject, project: r.project } : null,
    documents: r.documents || null,
    questions: r.questions || null,
    assumptions: r.assumptions || null, // {total, rows} of the batches' assumptions; null: the ledger's tables could not be read
  };
}

// What "needs attention" counts from the ledger: the pending sections and the recorded questions (the
// `questions` list's total, and of them the blocking ones). Without a ledger, and when /api/bulk failed
// (its card shows the error), both are zero: the list is drawn either way.
export function bulkAttention(v) {
  const ok = Boolean(v) && !v.error && !v.unavailable;
  const total = ok && v.questions ? v.questions.total || 0 : 0;
  return { pending: ok && v.p ? v.p.pending : 0, questions: { total, blocking: total ? v.r.blockingQuestions || 0 : 0 } };
}

// Items of "needs attention" that only matter once code is registered: with no Artifact they fold
// away under one line instead of leading the list.
export const IMPLEMENTATION_ITEMS = new Set(['badRuns', 'noTests', 'noRun', 'runsUnchecked', 'noCode', 'drift', 'missingUnits']);

export function splitAttention(items, docStage) {
  if (!docStage) return { lead: items, folded: [] };
  return { lead: items.filter((i) => !IMPLEMENTATION_ITEMS.has(i.key)), folded: items.filter((i) => IMPLEMENTATION_ITEMS.has(i.key)) };
}

// "Needs attention" by severity: errors, then warnings, then the rest, each in the order given. The first
// CARD_ROWS are lines; `rest` are the items past them, which the card names in words in one line.
const SEVERITY = { err: 0, warn: 1, info: 2 };
export function attentionLines(items) {
  const sorted = items.map((item, at) => ({ item, at })).sort((a, b) => (SEVERITY[a.item.tone] ?? 3) - (SEVERITY[b.item.tone] ?? 3) || a.at - b.at)
    .map((entry) => entry.item);
  return { lines: sorted.slice(0, CARD_ROWS), rest: sorted.slice(CARD_ROWS) };
}

// The gaps of a row of the feature-traces card (`gaps` of the answer) in words: the layers it rests on
// nothing of, no confirmed code, no tests.
export function gapWords(gaps, layerNames = {}) {
  return (gaps || []).map((gap) => (gap === 'code' ? S.ov.gap.code : gap === 'tests' ? S.ov.gap.tests
    : S.ov.gap.layer(layerNames[gap] ? `${layerNames[gap]} ${gap}` : gap)));
}

// Esc closes the drawer from anywhere in the overview, and from the page body: a click on plain
// text moves focus there, outside every element of the view. Keys another handler took are left alone.
export function closesDrawer({ key, defaultPrevented = false }, { selected, viewHidden, inView, onBody }) {
  return key === 'Escape' && !defaultPrevented && Boolean(selected) && !viewHidden && (inView || onBody);
}

// The label a bar segment prints: the first candidate that fits `room` px with LABEL_GAP to spare,
// else nothing. `measure(text)` is the text's width in px.
export const LABEL_GAP = 2;
export function fitLabel(room, candidates, measure) {
  return candidates.find((text) => text && measure(text) + LABEL_GAP <= room) || '';
}

// Keeps the segment labels of a bar fitting (`data-label`, optional `data-short`): segment widths are
// percentages, so the check runs again whenever the bar resizes (the drawer narrows every bar).
function fitLabels(bar) {
  const fit = () => {
    for (const seg of bar.querySelectorAll('[data-label]')) {
      const text = seg.firstElementChild;
      const style = getComputedStyle(seg);
      const room = seg.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      text.textContent = fitLabel(room, [seg.dataset.label, seg.dataset.short], (value) => {
        text.textContent = value;
        return text.getBoundingClientRect().width;
      });
    }
  };
  if (typeof ResizeObserver === 'function') new ResizeObserver(fit).observe(bar);
  else setTimeout(fit, 0);
  return bar;
}
const segment = (attrs, label, short = '') => h('span', { ...attrs, dataset: { label, short } }, h('span', { class: 't' }));

// A click made from the keyboard (Enter or Space on a button) carries no pointer press count.
export const byKeyboard = (event) => Boolean(event) && event.detail === 0;

// Puts the keyboard on a card's heading: the control that had it is gone with a redraw, or the card
// was jumped to from a button that is now off the screen. False when there is no such heading.
export function focusCard(card) {
  const head = card ? card.querySelector('h4') : null;
  if (!head) return false;
  head.setAttribute('tabindex', '-1');
  head.focus({ preventScroll: true });
  return true;
}

// /api/bulk as a value: the payload, or {error} when the ledger or index cannot be read.
const readBulk = (options) => loadBulk(options).catch((error) => ({ error }));
export const BULK_RETRY_MS = 10000; // a failed ledger read is tried again this often (the status poll's pace)

// Bound files with the ones only a suggested binding names marked: Scanner and other drafts propose
// bindings, and a suggested one is not a confirmed link.
const suggestedBadge = () => h('span', { class: 'st st-suggested', title: S.bindingSuggestedTitle }, S.bindingSuggested);
const fileLines = (paths, suggested) => paths.map((p) => (suggested.has(p) ? `${p} (${S.bindingSuggested})` : p)).join('\n');
function boundFiles(paths, suggestedPaths = []) {
  const suggested = new Set(suggestedPaths || []);
  return h('span', { class: 'bound' }, paths.map((p, i) => [i ? ', ' : '', h('code', null, p), suggested.has(p) ? [' ', suggestedBadge()] : null]));
}
// A file path as the trace table prints it: the file name, and its folder shortened to the last
// `keep` segments ("…/controller/") so two files of one name can be told apart.
export function fileLabel(path, keep = 1) {
  const parts = path.split('/');
  const name = parts.pop();
  const dir = parts.length > keep ? `…/${parts.slice(-keep).join('/')}/` : parts.length ? `${parts.join('/')}/` : '';
  return { dir, name };
}

// "Nodes with implements (1 confirmed)" when some count only through suggested bindings.
export function confirmedLabel(label, confirmed, all) {
  return confirmed === undefined || confirmed === null || confirmed === all ? label : `${label} · ${S.ov.confirmedOf(confirmed)}`;
}

const driftWord = (status) => S.ov.driftStatus[status] || status;

export class OverviewScreen {
  // `drawer` names the detail drawer's elements; without one (an older index.html) a picked
  // Node opens in the Connections tab. `harness` is the element above the grid for the harness band.
  // `openList(query)`: a list of the model in the Connections tab, named by its arguments ({kind, ...}, find.mjs).
  // `openBroken()`: the list of broken records; `openBrokenPath(path)`: that list with one record's file in the details.
  // `onOpened(id)`: a pick opened that Node in the drawer and its details are drawn (the page keeps its recent Nodes).
  // `openAddress(hash)`: an address of the page: a document, a batch or a ChangeSet in Focus (focusLink).
  constructor(root, { layerNames, openList, openNode, openReview = () => {}, openReport, openBroken = null, openBrokenPath = null, onOpened = () => {}, toast,
    drawer = null, harness = null, openAddress = () => {}, work = null, onApplied = () => {} }) {
    this.root = root;
    this.onApplied = onApplied; // (snapshotHash) => the page reads the model again after an apply of the pending card
    this.openAddress = openAddress;
    this.work = work; // the open-items card (open-items.mjs), the one Home draws too: read once per load
    this.harness = harness ? new HarnessBand(harness, { onChange: (changeSetId) => this.openFocus('change', changeSetId) }) : null;
    this.openBroken = openBroken;
    this.openBrokenPath = openBrokenPath;
    this.layerNames = layerNames;
    this.openList = openList;
    this.openNode = openNode;
    this.openReview = openReview; // () => the Review tab's queue: where suggested Edges are listed and decided
    this.onOpened = onOpened;
    this.openReport = openReport;
    this.toast = toast;
    this.hash = null;
    this.loaded = null; // the /api/overview payload on screen
    this.bulk = null; // the /api/bulk answer drawn with it: {result, gui} or {error}
    this.loading = null; // the load in flight
    this.retryTimer = null;
    this.selected = null;
    this.opener = null;
    this.drawer = drawer;
    if (drawer) {
      this.detail = new DetailPanel(drawer.body, { onNavigate: (id) => this.select(id), toast, idPrefix: 'ov-' });
      drawer.open.addEventListener('click', () => { if (this.selected) this.openNode(this.selected, this.detail.tab); });
      drawer.close.addEventListener('click', () => this.select(null));
      const view = drawer.root.parentElement;
      document.addEventListener('keydown', (event) => {
        if (!closesDrawer(event, { selected: this.selected, viewHidden: view.hidden, inView: view.contains(event.target),
          onBody: event.target === document.body || event.target === document.documentElement })) return;
        event.preventDefault();
        this.select(null);
      });
    }
  }

  // Pick a Node (or none): the drawer shows it, its feature button is marked, and the hash
  // remembers it. Picking the drawer's own Node again keeps it. `focus`: the
  // pick came from the keyboard, so the keyboard goes to the drawer, which sits hundreds of Tab
  // stops after the control that opened it (Esc closes it and gives the focus back to that control).
  select(id, { tab, opener, push = true, refresh = false, focus = false } = {}) {
    this.selected = id;
    this.paintSelection();
    if (!this.drawer) {
      if (id) this.openNode(id, tab);
      return;
    }
    if (id) {
      if (opener) this.opener = opener;
      if (refresh || tab || this.detail.nodeId !== id) {
        const opening = this.detail.nodeId !== id; // a pick or an address; not the drawer's own Node drawn again
        const shown = this.detail.show(id, tab);
        if (opening) shown.then(() => this.onOpened(id));
      }
    } else {
      this.detail.empty();
      const back = this.opener;
      this.opener = null;
      if (back && back.isConnected && this.drawer.root.contains(document.activeElement)) back.focus();
    }
    this.drawer.root.hidden = !id;
    if (this.drawer.splitter) this.drawer.splitter.hidden = !id;
    if (id && focus) {
      this.drawer.root.setAttribute('tabindex', '-1');
      this.drawer.root.focus({ preventScroll: true });
    }
    if (push) history.replaceState(null, '', id ? `#overview/${id}` : '#overview');
  }

  // Marks the picked Node's feature button.
  paintSelection() {
    if (!this.root) return; // nothing drawn yet
    for (const chip of this.root.querySelectorAll('.fbtn')) {
      const on = chip.dataset.id === this.selected;
      chip.classList.toggle('on', on);
      chip.setAttribute('aria-pressed', String(on));
    }
  }

  // A list of the model in the Connections tab. The control it was opened from is kept: Back shows this
  // tab again while the keyboard stands on a control that went with the list, and `show` hands it back.
  list(query) {
    this.from = document.activeElement;
    this.openList(query);
  }

  // The list of one item of this screen, in the Connections tab (kind `ids`): the server makes it from the
  // figures this screen counts (the answer's `items`).
  openItem(item, more = {}) {
    this.list({ kind: 'ids', item, ...more });
  }

  // A document, a batch or a ChangeSet in Focus. As with a list, the control it was opened from is kept.
  openFocus(kind, id) {
    this.from = document.activeElement;
    this.openAddress(focusLink(kind, id));
  }

  // A link of a card to Focus: the text, its full form in the title.
  focusButton(kind, id, text, title) {
    return h('button', { type: 'button', class: 'link', title: title || null, dataset: { [kind]: id }, onclick: () => this.openFocus(kind, id) }, text);
  }

  card(span, title, sub, command, ...body) {
    return card({ span, title, sub, command, onCopied: this.toast }, ...body);
  }

  stat(value, label, { tone, onclick, title } = {}) {
    const number = onclick && value
      ? h('button', { type: 'button', class: `n link ${tone || ''}`, onclick, title: title || label }, String(value))
      : h('div', { class: `n ${tone || ''}` }, String(value));
    return h('div', { class: 'stat-item' }, number, h('small', null, label));
  }

  // Draws the screen once per snapshot; later calls keep it. While /api/bulk is failing, every
  // return to the tab asks for it again.
  show(force = false) {
    const from = this.from; // the control a list was opened from (list)
    this.from = null;
    if (!force && this.hash && this.root.childElementCount) {
      if (this.bulk && this.bulk.error) this.retryBulk();
      // The design folder changes without the model (an AI's `inspan change` leaves a prepared request): the
      // pending-approval card alone is read again on every return to the tab.
      this.loadPending();
      // Back from that list: the keyboard is on nothing a person sees, and returns to the control. A person
      // who came by the tab's button, or to a screen drawn anew, keeps the keyboard where it is.
      if (from && from.isConnected && !from.closest('[hidden]') && adrift()) from.focus();
      return Promise.resolve();
    }
    if (this.loading && !force) return this.loading;
    const loading = this.load(force).finally(() => { if (this.loading === loading) this.loading = null; });
    this.loading = loading;
    return loading;
  }

  // `force`: the page read the model again ("model changed", a retry): /api/bulk is read again too. A load
  // that a later one started after is late: its answers and its failure are dropped, the screen is the later one's.
  async load(force = false) {
    this.turn = (this.turn || 0) + 1;
    const turn = this.turn;
    const late = () => turn !== this.turn;
    clearTimeout(this.retryTimer);
    this.hash = null; // set again once the grid is drawn
    clear(this.root, h('div', { class: 'loading big', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), S.ov.computing));
    let payload;
    let bulk;
    try {
      payload = await api('/api/overview');
      if (late()) return;
      // /api/bulk is asked for only now: no other tab reads it, the server answers one Core read at a
      // time, and the ledger's map can take longer than everything else this tab reads. The answer the
      // loader keeps is taken when it was computed on this snapshot; one on its way from before may be
      // older (the model changed since it was asked for): then the one of this snapshot is asked for.
      bulk = await readBulk({ snapshot: payload.result.snapshotHash, force });
      if (bulk.gui && bulk.gui.snapshotHash && bulk.gui.snapshotHash !== payload.result.snapshotHash) {
        bulk = await readBulk({ snapshot: payload.result.snapshotHash });
      }
    } catch (error) {
      if (late()) return;
      clear(this.root, errorBox(error));
      if (this.harness) this.harness.showError(error);
      return;
    }
    if (late()) return;
    this.loaded = payload;
    this.recent = null; // the recent changes of this snapshot: asked for once the grid is drawn
    this.pending = null; // the pending-approval answer (/api/pending): asked for once the grid is drawn
    try {
      this.draw(bulk);
      this.hash = payload.result.snapshotHash;
      const recent = this.loadRecent(late);
      const pending = this.loadPending(late);
      const work = this.work ? this.work.read() : null; // open items of this snapshot: the slowest read, after the grid
      if (this.harness) await this.harness.show({ overview: payload.result, bulk });
      await recent;
      await pending;
      await work;
    } catch (error) { // nothing a card's own guard (part) caught: an error box, never the spinner for good
      console.error(error);
      const failure = { code: 'INTERNAL_ERROR', message: String((error && error.message) || error) };
      if (!this.hash) clear(this.root, errorBox(failure)); // the grid itself failed; the next show() loads again
      if (this.harness) this.harness.showError(failure);
    }
  }

  // The recent changes card: the first CARD_ROWS rows of the list `changes` (its default view: the ChangeSets
  // that have a record file, newest first) and its total, as /api/find answers them. A later load's answer wins.
  async loadRecent(late = () => false) {
    let recent;
    try {
      recent = (await api('/api/find', { params: { kind: 'changes', limit: CARD_ROWS } })).result;
    } catch (error) {
      recent = { error };
    }
    if (late()) return;
    this.recent = recent;
    this.paintRecent();
  }

  // The pending-approval card (pending.mjs): prepared requests in the design folder that wait for a person. It
  // stands first in the grid while something waits; otherwise its place is hidden. A later load's answer wins.
  async loadPending(late = () => false) {
    const answer = await readPending();
    if (late()) return;
    this.pending = answer;
    this.paintPending();
  }

  // The review panel's controller (pending-review.mjs): made once, so an open panel and the last decision outlive a
  // new read of the card and a new drawing of the grid.
  get pendingReview() {
    if (!this.reviewer) this.reviewer = pendingReview(this, { onApplied: (hash) => (this.onApplied || (() => {}))(hash), idPrefix: 'ov-' });
    return this.reviewer;
  }

  paintPending() {
    if (!this.pendingBox) return;
    const review = this.pendingReview;
    review.keepFocus(() => { // a read of the card keeps the keyboard on the control it was on
      const found = this.pending || review.hasTop() ? pendingCard(this.pending, { toast: this.toast, openReview: () => this.openReview(), review }) : null;
      clear(this.pendingBox, found);
      this.pendingBox.hidden = !found;
    });
  }

  // Draws the grid from the loaded overview and a /api/bulk answer. A failed answer leaves the
  // ledger card as an error box and is asked for again every BULK_RETRY_MS.
  draw(bulk, { refresh = true } = {}) {
    this.bulk = bulk;
    this.render(this.loaded.result, this.loaded.gui, bulk, { refresh });
    clearTimeout(this.retryTimer);
    if (bulk && bulk.error) this.retryTimer = setTimeout(() => this.retryBulk({ timed: true }), BULK_RETRY_MS);
  }

  // /api/bulk failed (the ledger or index was moved or rewritten while the server runs): read it
  // again. Still failing: the card keeps the latest error. Back: the whole grid is drawn again with
  // the ledger figures, without a page reload. A timed try waits while the screen is not looked at.
  async retryBulk({ timed = false } = {}) {
    if (!this.bulk || !this.bulk.error || this.retrying) return;
    clearTimeout(this.retryTimer);
    const view = this.root.closest('main');
    const loaded = this.loaded;
    if (!(timed && ((view && view.hidden) || document.hidden))) {
      this.retrying = true;
      const bulk = await readBulk({ snapshot: this.hash });
      this.retrying = false;
      if (this.loaded !== loaded) return; // a reload drew the screen again meanwhile
      if (!bulk.error) {
        // The grid is drawn again and the "Try again" button goes with the error card: when the
        // keyboard was in that card it stays on the ledger card, not on the page body.
        const held = Boolean(this.bulkBox) && this.bulkBox.contains(document.activeElement);
        this.draw(bulk, { refresh: false });
        if (held) focusCard(this.bulkBox);
        if (this.harness) this.harness.setBulk(bulk);
        return;
      }
      const before = this.bulk.error;
      this.bulk = bulk;
      if (this.bulkBox && (before.code !== bulk.error.code || before.message !== bulk.error.message)) {
        const card = this.bulkCard(bulk);
        this.bulkBox.replaceWith(card);
        this.bulkBox = card;
      }
    }
    this.retryTimer = setTimeout(() => this.retryBulk({ timed: true }), BULK_RETRY_MS);
  }

  // One card of the grid. A card that cannot be built shows an error box in its place and the
  // others still draw: the screen never stays on its spinner because of one card.
  part(title, build) {
    try {
      return build();
    } catch (error) {
      console.error(error);
      return this.card('span12', title, null, null, errorBox({ code: 'INTERNAL_ERROR', message: String((error && error.message) || error) }));
    }
  }

  // "All N ›" closing a card: the list it opens has N rows (N is that list's total, sent with the card).
  // Zero opens nothing: the words stay as text.
  allRow(n, open, title) {
    return h('p', { class: 'allrow' }, n && open
      ? h('button', { type: 'button', class: 'link', title, 'aria-label': S.ov.allName(n, title), onclick: open }, S.ov.all(n)) // named by what it counts
      : h('span', { class: 'note' }, S.ov.all(n || 0)));
  }

  // The warnings Core gave with the figures: the first CARD_ROWS, then how many more in words.
  warningsBox(d) {
    const shown = capped(d.warnings);
    const total = Math.max(d.warningCount ?? 0, (d.warnings || []).length);
    if (!total) return null;
    return h('div', { class: 'card span12 warnbox', role: 'note' }, h('ul', null, shown.map((w) => h('li', null, w)),
      total > shown.length ? h('li', { class: 'more' }, S.ov.moreWarnings(total - shown.length)) : null));
  }

  // The folded "Detailed figures": nothing of it is built until it is opened the first time.
  detailsFold(d, cli) {
    const fold = h('details', { class: 'span12 ovdetails' }, h('summary', null, S.ov.details));
    fold.addEventListener('toggle', () => {
      if (!fold.open || fold.childElementCount > 1) return;
      fold.append(h('div', { class: 'ov inner' }, this.detailCards(d, cli)));
    });
    return fold;
  }

  render(d, gui, bulk = null, { refresh = true } = {}) {
    const cli = gui.cli;
    const pendingAct = this.reviewer ? this.reviewer.focused() : null; // the grid is drawn anew: the card's keyboard stays
    this.data = d;
    this.runsChecked = d.implementation.testRuns !== null; // null: Core could not read the test runs (a broken model record)
    let view;
    try {
      view = bulkView(bulk);
    } catch (error) { // an answer this page cannot read counts as a failed read: the card says so, the rest draws
      console.error(error);
      view = { error: { code: 'INTERNAL_ERROR', message: String((error && error.message) || error) } };
    }
    const traces = this.part(S.ov.traces, () => this.traceCard(d));
    // Questions and suggested Edges share a row when both are there.
    const questions = this.part(S.ov.issues.title, () => this.questionsCard(view));
    const suggested = this.part(S.ov.issues.suggestedTitle, () => this.suggestedCard(d));
    if (questions && suggested) {
      questions.classList.replace('span12', 'span7');
      suggested.classList.replace('span12', 'span5');
    }
    this.bulkBox = this.part(S.ov.bulk.title, () => this.bulkCard(bulk, view));
    clear(this.root,
      this.pendingBox = h('div', { class: 'span12 pendbox', hidden: true, dataset: { card: 'pending' } }),
      this.part(S.ov.brokenTitle, () => this.brokenCard(d, cli, gui.repair)),
      this.work ? this.work.element() : null, // drawn again as it stands: its answer is read once per load
      this.part(S.ov.ladder.title, () => this.card('span7 r2', S.ov.ladder.title, S.ov.ladder.sub, cli.nodes, this.ladder(d))),
      this.part(S.ov.attention, () => this.card('span5', S.ov.attention, null, cli.validate, this.attention(d, view))),
      this.part(S.ov.recent, () => this.recentCard(d, cli)),
      this.bulkBox,
      traces,
      questions,
      suggested,
      this.part(S.ov.warningsTitle, () => this.warningsBox(d)),
      this.part(S.ov.details, () => this.detailsFold(d, cli)),
      h('div', { class: 'span12 actions' },
        h('span', { class: 'note' }, gui.cached ? `${S.ov.cached} · ${gui.elapsedMs} ms` : `${gui.elapsedMs} ms`),
        h('button', { type: 'button', class: 'primary', onclick: () => this.openReport() }, S.ov.toReport)));
    this.paintPending();
    if (pendingAct) this.reviewer.focus(pendingAct);
    this.paintSelection();
    if (refresh && this.selected && this.drawer) this.select(this.selected, { push: false, refresh: true }); // a reload or a deep link
  }

  // One row per layer: a Node bar and a link bar, each on one scale shared by all rows, with
  // every length also printed. Links into earlier layers are filled in the target layer's colour;
  // links into later layers are hollow. Code and tests close the ladder as one line.
  ladder(d) {
    const { rows, maxCount, maxLinks, cross } = ladderRows(d.layers, d.layerFlows);
    const L = S.ov.ladder;
    const name = (layer) => `${this.layerNames[layer] || layer} ${layer}`;
    const pct = (n, max) => `${(100 * n) / max}%`;
    // A segment prints its number only where it fits (fitLabels); the title always has it.
    const seg = (row, f, forward) => segment({ class: forward ? 'lseg fwd' : 'lseg',
      style: { width: forward ? pct(f.n, maxLinks) : pct(f.n, row.backTotal), '--c': layerVar(f.to) },
      title: L.segTitle(name(row.layer), name(f.to), f.n) }, String(f.n));
    const grid = h('div', { class: 'ladder' },
      h('div', { class: 'hd' }, L.layer), h('div', { class: 'hd' }, L.nodes), h('div', { class: 'hd' }, L.links),
      h('div', { class: 'hd r', title: L.usedTitle }, L.used));
    for (const row of rows) {
      const style = { '--c': layerVar(row.layer), '--ct': layerTextVar(row.layer) };
      const links = row.count || row.backTotal || row.forwardTotal
        ? [h('div', { class: 'rests', role: 'img', 'aria-label': L.restsLabel(row.backTotal, row.forwardTotal) },
          row.back.length ? h('span', { class: 'segs', style: { width: pct(row.backTotal, maxLinks) } }, row.back.map((f) => seg(row, f, false))) : null,
          row.forward.map((f) => seg(row, f, true))),
        h('span', { class: 'rsum' }, h('b', null, String(row.backTotal)), ' ←', row.forwardTotal ? ` · ${row.forwardTotal} →` : '')]
        : h('span', { class: 'muted' }, L.empty);
      grid.append(
        h('div', { class: 'cell' }, h('button', { type: 'button', class: 'lname', style, title: S.ov.listLayer(row.layer),
          onclick: () => this.list({ kind: 'nodes', row: row.layer }) }, h('i', { 'aria-hidden': 'true' }), h('b', null, this.layerNames[row.layer] || row.layer),
        h('small', null, row.layer))),
        h('div', { class: 'cell' }, h('div', { class: `lbar${row.count ? '' : ' none'}`, style },
          row.count ? h('span', { class: 'fill', style: { width: pct(row.count, maxCount) } }) : null),
        h('span', { class: 'n' }, String(row.count))),
        h('div', { class: 'cell' }, links),
        h('div', { class: 'cell used' }, row.count ? String(row.incoming) : h('span', { class: 'muted' }, '·')));
    }
    const im = d.implementation;
    const cov = im.coverage;
    // Features whose latest run passed on current test code: Core's count, the one the harness band shows.
    const passing = this.runsChecked ? cov.specsWithPassingRun : S.ov.notChecked;
    grid.append(h('div', { class: 'sep' }), h('div', { class: 'cell' }, h('b', { class: 'muted' }, L.codeRow)),
      h('div', { class: 'cell impl' }, im.artifacts.files
        ? L.code(im.artifacts.files, cov.withImplements, cov.implementationNodes, cov.specsWithVerifies, cov.specNodes, passing,
          cov.withConfirmedImplements ?? cov.withImplements, cov.specsWithConfirmedVerifies ?? cov.specsWithVerifies)
        : L.noCode(cov.implementationNodes, cov.specNodes)));
    return [fitLabels(grid), h('div', { class: 'legend' },
      h('span', null, h('i', { class: 'sw', 'aria-hidden': 'true' }), L.legendTarget),
      h('span', null, h('i', { class: 'sw f', 'aria-hidden': 'true' }), L.legendForward),
      h('span', null, L.legendScale(maxLinks)),
      h('span', null, L.legendUsed),
      h('span', null, L.legendCross(cross, d.relations.totals.confirmed)))];
  }

  testCell(f) {
    const run = f.latestTestRun;
    if (!f.verifies.length) return h('span', { class: 'badge plain warn' }, S.ov.noTests);
    if (!run) return this.runsChecked ? h('span', { class: 'badge plain muted' }, S.noRuns) : this.runsUnchecked();
    const good = run.outcome === 'passed' && run.freshness === 'current';
    const text = run.outcome !== 'passed' ? S.ov.testFailed : run.freshness !== 'current' ? S.ov.testStale : S.ov.testPassed;
    const button = h('button', { type: 'button', class: `badge plain ${good ? 'ok' : run.outcome !== 'passed' ? 'err' : 'warn'}`,
      title: `${run.outcome} · ${run.freshness} · ${localTime(run.finishedAt)}` }, text);
    button.addEventListener('click', (event) => this.select(f.id, { tab: 'code', opener: button, focus: byKeyboard(event) }));
    return button;
  }

  // A row's gaps on one line, cut at the end when long; every gap is in the tooltip, and each one is
  // also drawn in its own cell (a dot under a layer, no code, no tests).
  gapLine(words) {
    return h('span', { class: 'gapline', title: words.join(' · ') }, words.map((word, i) => [i ? ' · ' : '', h('span', null, word)]));
  }

  // A test cell whose run state Core could not read (a broken record): "not checked", not "no run".
  runsUnchecked() {
    return h('span', { class: 'badge plain warn', title: S.ov.runsUncheckedTitle }, S.ov.notChecked);
  }

  // The first bound file on one line: its name, then its shortened folder (fileLabel), which gives way
  // first when the room is short; every full path is in the tooltip. A row stays one line however
  // long the paths are.
  codeCell(f) {
    if (!f.implements.length) return h('span', { class: 'tempty', title: S.ov.noCode }, '·');
    const [first, ...rest] = f.implements;
    const suggested = new Set(f.suggestedImplements || []);
    const { dir, name } = fileLabel(first);
    const button = h('button', { type: 'button', class: 'link tfiles', title: fileLines(f.implements, suggested) },
      h('code', null, name), dir ? h('span', { class: 'dir' }, dir) : null,
      suggested.has(first) ? suggestedBadge() : null, rest.length ? h('span', { class: 'more' }, S.ov.andMore(rest.length)) : null);
    button.addEventListener('click', (event) => this.select(f.id, { tab: 'code', opener: button, focus: byKeyboard(event) }));
    return button;
  }

  featureButton(f) {
    const button = h('button', { type: 'button', class: 'fbtn', title: `${f.key} ${f.title}`, dataset: { id: f.id }, 'aria-pressed': 'false' },
      h('code', null, f.key), h('span', null, f.title));
    button.addEventListener('click', (event) => this.select(f.id === this.selected ? null : f.id, { opener: button, focus: byKeyboard(event) }));
    return button;
  }

  // The features whose trace has a gap (the answer's `traces.features`: most gaps first, then by Node ID),
  // CARD_ROWS at most. A row counts the Nodes the feature rests on in each layer (a bar against the layer's
  // size), names its code and tests, and says its gaps in words. "All N ›" opens every feature (`features`).
  traceCard(d) {
    const t = d.traces;
    const all = this.allRow(t.total, () => this.list({ kind: 'features' }), S.ov.allFeatures);
    if (!t.total) {
      return h('details', { class: 'span12 ovdetails' }, h('summary', null, `${S.ov.traces} — ${S.ov.noFeatures}`));
    }
    const features = capped(t.features);
    const summary = h('p', { class: 'summary' }, S.ov.tracesSummary(t.gapped ?? features.length, t.total));
    if (!features.length) return this.card('span12', S.ov.traces, S.ov.tracesSub, null, summary, all);
    const sizes = Object.fromEntries(this.data.layers.map((l) => [l.layer, l.count]));
    const { columns, rows } = traceCounts(features, sizes);
    const withCode = Boolean(this.data.implementation.artifacts.files);
    const head = h('tr', null, h('th', { scope: 'col' }, S.ov.feature),
      columns.map((l) => h('th', { scope: 'col', class: 'l', style: { color: layerTextVar(l) } }, this.layerNames[l] || l,
        h('span', null, `${l} · ${sizes[l] || 0}`))),
      withCode ? [h('th', { scope: 'col' }, S.ov.code), h('th', { scope: 'col' }, S.ov.tests)] : null,
      h('th', { scope: 'col' }, S.ov.gapsCol));
    const body = h('tbody', null, features.map((f, i) => {
      const row = rows[i];
      const counts = row.empty
        ? h('td', { colspan: String(columns.length), class: 'c' }, h('span', { class: 'badge plain warn' }, S.ov.noUpstream))
        : columns.map((l) => h('td', { class: 'c' }, row.counts[l]
          ? h('span', { class: 'fcell', style: { '--c': layerVar(l) }, title: S.ov.restsOn(row.counts[l], l) }, h('b', null, String(row.counts[l])),
            h('span', { class: 'mini' }, h('i', { style: { width: `${(100 * row.counts[l]) / Math.max(1, sizes[l] || 0)}%` } })))
          : h('span', { class: 'tempty', title: S.ov.noLink }, '·')));
      return h('tr', { dataset: { id: f.id } },
        h('th', { scope: 'row' }, this.featureButton(f)), counts,
        withCode ? [h('td', null, this.codeCell(f)), h('td', null, this.testCell(f))] : null,
        h('td', { class: 'gaps' }, this.gapLine(gapWords(f.gaps, this.layerNames))));
    }));
    return this.card('span12', S.ov.traces, S.ov.tracesSub, null, summary,
      h('div', { class: 'tablewrap' }, h('table', { class: 'ftable' }, h('thead', null, head), body)),
      h('p', { class: 'note' }, S.ov.traceMatrixNote, ` ${S.ov.traceNote}`), all);
  }

  // Only what needs a look, as sentences; nothing listed means nothing to do. Errors first, then
  // warnings, then the rest: CARD_ROWS lines, the items past them named in words in one line. An item
  // whose number is the total of a list of kind `ids` (`items` of the answer: the server counts it with
  // the function that makes the list) opens that list ("Show").
  attention(d, v = null) {
    const im = d.implementation;
    const sets = d.items || {};
    const { pending } = bulkAttention(v);
    const A = S.ov.att;
    const listed = (key, tone) => [key, sets[key] || 0, tone, A[key], () => this.openItem(key)];
    const broken = d.broken ? d.broken.count : 0;
    const items = [
      ['broken', broken, 'err', A.broken, this.openBroken ? () => { this.from = document.activeElement; this.openBroken(); } : null],
      ['errors', d.checks.validationErrors, 'err', A.errors, null],
      ['cycles', d.checks.cycles.length, 'err', A.cycles, null],
      ['pendingSections', pending, 'warn', A.pendingSections, null],
      // Recorded questions, suggested Edges and files without a current observation are not here: the first are
      // the questions-and-assumptions card's, the others open items (the card of open-items.mjs, one source for both tabs).
      listed('badRuns', 'err'),
      listed('noTests', 'warn'),
      listed('noRun', 'warn'),
      listed('runsUnchecked', 'warn'),
      listed('noCode', 'warn'),
      ['drift', im.drift.status === 'drift' ? im.drift.summary.warning : 0, 'warn', S.ov.att.drift, null],
      ['missingUnits', im.units.status === 'checked' ? im.units.missing : 0, 'warn', S.ov.att.missingUnits, null],
      listed('isolated', 'warn'),
      listed('disputed', 'warn'), // Nodes that open conflict records name (content.x-conflicts): the person decides
      listed('quality', 'info'), // one row a finding: a Node with two warnings is in the list twice
    ].filter(([, count]) => count > 0).map(([key, count, tone, text, action]) => ({ key, count, tone, text, action }));
    if (!items.length) return h('p', { class: 'allclear' }, S.ov.allClear);
    const { lead, folded } = splitAttention(items, !im.artifacts.files);
    const { lines, rest } = attentionLines(lead);
    const line = (i) => h('li', { class: i.tone, dataset: { item: i.key } },
      h('i', { 'aria-hidden': 'true' }), h('b', null, String(i.count)), h('span', null, i.text(i.count)),
      i.action ? h('button', { type: 'button', class: 'small', onclick: i.action }, S.ov.show) : null);
    return h('ul', { class: 'attention' }, lines.map(line),
      rest.length ? h('li', { class: 'rest' }, A.more(rest.length, rest.map((i) => `${i.text(i.count)} ${i.count}`).join(' · '))) : null,
      folded.length ? h('li', { class: 'fold' }, h('details', null, h('summary', null, S.ov.att.implFold(folded.length)),
        h('ul', null, attentionLines(folded).lines.map(line)))) : null);
  }

  // The broken model records (only when there are any): the first CARD_ROWS in the order of the list of broken
  // records (by file). A broken Node opens like any Node; an
  // Edge, View or Artifact record opens by its file in the Connections tab, beside the list of broken records.
  // Each row carries its copyable `inspan repair` command (gui.repair; the GUI never runs it), and the command
  // for all of them closes the card. "All N ›" opens the list of broken records: N is the card's number.
  brokenCard(d, cli, repair = null) {
    const b = d.broken;
    if (!b) return null;
    const items = capped(b.items);
    const detached = b.detachedCount ?? 0;
    if (!(items.length || detached)) return null;
    const C = S.ov.brokenCols;
    const open = (entry) => (entry.entity === 'node' ? () => this.select(entry.id)
      : this.openBrokenPath ? () => this.openBrokenPath(entry.path) : null);
    const fix = (path) => {
      const found = repairFor(repair, path);
      if (!found) return '';
      if (!found.command) return h('span', { class: 'note' }, found.reason || '');
      // A restore that drops outside edits also offers the rewrite that keeps them.
      return found.rewrite ? h('span', null, cliButton(found.command, this.toast), ' ',
        h('span', { class: 'note', title: found.droppedEdits.join(', ') }, S.broken.dropsEdits), ' ', cliButton(found.rewrite, this.toast))
        : cliButton(found.command, this.toast);
    };
    const label = (entry) => h('span', null, h('span', { class: 'pill err' }, S.broken.entity[entry.entity] || entry.entity), ' ',
      h('b', null, brokenName(entry)));
    const rows = items.map((entry) => {
      const action = open(entry);
      const name = label(entry);
      return [action ? h('button', { type: 'button', class: 'link', onclick: action, title: entry.id }, name) : name,
        h('code', { class: 'path' }, entry.path), S.broken.cause[entry.cause] || entry.cause, h('span', { class: 'clip' }, firstError(entry)),
        fix(entry.path)];
    });
    const commands = repairCommands(repair);
    const count = b.count;
    const openAll = this.openBroken ? () => { this.from = document.activeElement; this.openBroken(); } : () => this.list({ kind: 'broken' });
    return this.card('span12 brokencard', `${S.ov.brokenTitle} ${count}`, S.ov.brokenSub, cli.repairCheck || cli.validate,
      rows.length ? h('div', { class: 'tablewrap' }, table([C.record, C.path, C.cause, C.error, C.repair], rows)) : null,
      detached ? h('p', { class: 'note' }, S.ov.brokenDetached(detached)) : null,
      commands.length ? h('ul', { class: 'plain clis' }, commands.map(([name, command]) =>
        h('li', null, h('span', null, S.broken.cli[name] || name), ' ', cliButton(command, this.toast)))) : null,
      this.allRow(count, openAll, S.ov.allBroken));
  }

  // "From documents to the model": read-only, the ledger's progress and the documents with an open section
  // (the first CARD_ROWS rows of the list `documents`; "All K ›" opens it). Nothing here edits the ledger or the model.
  // "Needs attention" opens this card and the others by name (revealCard).
  bulkCard(bulk, v = bulkView(bulk)) {
    const card = this.bulkParts(bulk, v);
    if (card) card.dataset.card = 'documents';
    return card;
  }

  // How to start the server with a ledger (`unavailable.cli`, the lists' own words), or why the ledger could not be read.
  unavailableNote(why, text) {
    if (why.cli) return h('p', { class: 'note noledger' }, text, ' ', restartButton(why.cli, this.toast));
    return errorBox(why.error || { code: 'INVALID_INPUT', message: why.state });
  }

  bulkParts(bulk, v) {
    if (!v) return null;
    const B = S.ov.bulk;
    // The server's own message (which file, why), then how the read is tried again.
    if (v.error) {
      return this.card('span12', B.title, B.failed, null, errorBox(v.error),
        h('p', { class: 'note retry' }, B.retryNote(BULK_RETRY_MS / 1000), ' ',
          h('button', { type: 'button', class: 'small', onclick: () => this.retryBulk() }, S.retry)));
    }
    if (v.unavailable) return this.card('span12', B.title, B.sub, null, this.unavailableNote(v.unavailable, B.noLedger));
    const { r, p, done } = v;
    const mismatch = v.mismatch ? h('p', { class: 'warnbox', role: 'note' }, B.mismatch(v.mismatch.ledger, v.mismatch.project)) : null;
    // Every section of the ledger in one bar: each segment's length is its share of all sections.
    const pct = (n) => (p.total ? (100 * n) / p.total : 0);
    // A narrow segment prints only its number, or nothing (fitLabels); the title always has both.
    const share = (cls, n, text) => (n ? segment({ class: cls, style: { width: `${pct(n)}%` }, title: `${text} ${n}` }, `${text} ${n}`, String(n)) : null);
    const bar = fitLabels(h('div', { class: 'secbar', role: 'img', 'aria-label': B.percent(done, p.reflected, p.total, v.handled, p.reflected + v.decided) },
      share('ok', p.reflected, B.reflected), share('batched', p.batched, B.batched),
      share('decided', v.decided, B.decided), share('pending', p.pending, B.pending)));
    const fact = (text, n) => (n === null || n === undefined ? null : [text, ' ', h('b', null, String(n))]);
    const facts = [fact(B.sections, p.total), fact(B.documents, r.indexedDocuments), fact(B.batches, r.batchCount), fact(B.pending, p.pending)]
      .filter(Boolean);
    const summary = h('p', { class: 'summary' }, facts.flatMap((f, i) => (i ? [' · ', ...f] : f)));
    const note = h('p', { class: 'note' }, B.note(r.ledgerRevision), r.warnings ? ` · ${B.warnings(r.warnings)}` : '');
    return this.card('span12', B.title, B.sub, bulk.gui && bulk.gui.cli, mismatch, bar, summary,
      v.documents ? this.docTable(v.documents) : null, note);
  }

  // The documents with an open section (pending, batched, deferred), most first: CARD_ROWS rows of the list
  // `documents`, each counted in words, and "All K ›" (K: that list's total). A path opens its document Focus.
  docTable(list) {
    const B = S.ov.bulk;
    if (list.head && list.head.unavailable) return this.unavailableNote(list.head.unavailable, B.noLedger);
    const rows = capped(list.rows);
    const all = this.allRow(list.total, () => this.list({ kind: 'documents' }), B.allDocs);
    if (!rows.length) return [h('p', { class: 'note' }, B.noOpen), all];
    const C = B.cols;
    return [h('p', { class: 'note' }, B.openDocs),
      h('div', { class: 'tablewrap ovrows ovdocs' }, table([C.doc, C.open, C.states, C.nodes, C.questions], rows.map((row) => this.docRow(row)), [1, 4])),
      all];
  }

  // One document: its path (the file name first, then its folder, so a long folder never hides the name), its
  // open sections of all, its sections per state, its Nodes (exact and approximate) and its recorded questions,
  // all as words and numbers on one line.
  docRow(row) {
    const B = S.ov.bulk;
    const slash = row.path.lastIndexOf('/');
    const name = this.focusButton('doc', row.id, [row.path.slice(slash + 1), slash < 0 ? null : [' ', h('span', { class: 'dir' }, row.path.slice(0, slash + 1))]],
      B.docTitle(row.path));
    name.classList.add('docname');
    const states = B.docBar(row.states);
    return [h('span', null, name, row.classification === 'design' ? null : [' ', h('span', { class: 'cls' }, B.cls[row.classification] || row.classification)]),
      B.ofSections(row.open, row.sections),
      h('span', { class: 'note', title: states }, states),
      row.nodes.exact || row.nodes.approximate ? B.docNodes(row.nodes.exact, row.nodes.approximate) : '·',
      row.questions ? B.docQuestions(row.questions, row.blocking) : '·'];
  }

  revealCard(name) {
    const target = this.root.querySelector(`[data-card="${name}"]`);
    if (!target) return;
    target.scrollIntoView({ block: 'start', behavior: 'smooth' });
    const summary = target.querySelector('details');
    if (summary) summary.open = true;
    focusCard(target); // the "Show" button that asked is off the screen now: the keyboard follows the jump
  }

  // Questions and assumptions: what Modeling left in its Proposals, as bulk link --proposal-file copied them into the
  // ledger. A question's state comes from its batch (questionState): the ledger keeps no answer, so no state is
  // "answered", and a row copies a request that has the AI put the answer in the normal way (a Proposal, linked
  // again). CARD_ROWS rows of the list `questions` (blocking first), "All N ›" opens it; CARD_ROWS assumptions
  // (gui_source.assumptions_head: newest batch first), each with its batch and document, and the list `batches`
  // (an assumption is read whole in its batch's Focus). A batch and a document open in Focus. Nothing here writes.
  questionsCard(v) {
    if (!v || v.error) return null;
    const I = S.ov.issues;
    const card = (title, command, ...body) => {
      const made = this.card('span12', title, I.sub, command, ...body);
      made.dataset.card = 'questions';
      return made;
    };
    if (v.unavailable) return card(I.title, null, this.unavailableNote(v.unavailable, I.noLedger));
    const list = v.questions;
    if (!list) return null;
    if (list.head && list.head.unavailable) return card(I.title, null, this.unavailableNote(list.head.unavailable, I.noLedger));
    const rows = capped(list.rows);
    const assumed = v.assumptions || { total: 0, rows: [] };
    const assumptions = capped(assumed.rows);
    const state = (batchState) => S.ov.bulk.state[batchState] || batchState;
    const batch = (row) => [this.focusButton('batch', row.batchId, row.batchId, `${row.batchId} · ${state(row.batchState)}`), ' ',
      h('span', { class: 'note' }, state(row.batchState))];
    const doc = (row) => (row.first ? [this.focusButton('doc', row.first.id, row.first.path.split('/').pop(), row.first.path),
      row.documents > 1 ? h('span', { class: 'note' }, ` ${S.ov.andMore(row.documents - 1)}`) : null] : '·');
    const status = (q) => {
      const found = questionState(q);
      const ask = I.ask[found] ? I.ask[found](q) : null;
      return [h('span', { class: `badge plain ${QUESTION_TONE[found]}`, title: I.stateTitle[found], dataset: { state: found } }, I.state[found]),
        ask ? [' ', askButton(ask, I.askName(q.id), this.toast, I.askLabel)] : null];
    };
    const questions = rows.length
      ? h('div', { class: 'tablewrap ovrows ovqs' }, table([I.question, I.stateCol, I.batch, I.docs, I.relatedCol], rows.map((q) => [
        h('span', { class: 'qline', title: q.text }, q.blocking ? [h('span', { class: 'badge plain warn' }, `! ${I.blocking}`), ' '] : null, q.text),
        status(q), batch(q), doc(q), q.nodes ? String(q.nodes) : '·']), [4]))
      : h('p', { class: 'note' }, I.none);
    const assumes = assumptions.length
      ? h('div', { class: 'tablewrap ovrows ovas' }, table([I.assumption, I.batch, I.docs], assumptions.map((a) => [
        h('span', { class: 'qline', title: a.text }, a.text), batch(a), doc(a)])))
      : h('p', { class: 'note' }, I.noAssumptions);
    return card(`${I.title} · ${I.counts(list.total, assumed.total)}`, list.head && list.head.cli,
      h('h5', { class: 'ovsub' }, I.questionsHead), questions,
      rows.length ? h('p', { class: 'note' }, I.answerNote) : null,
      this.allRow(list.total, () => this.list({ kind: 'questions' }), I.allQuestions),
      h('h5', { class: 'ovsub' }, I.assumptionsHead), assumes,
      assumed.total ? h('p', { class: 'allrow' }, h('button', { type: 'button', class: 'link', dataset: { act: 'batches' },
        onclick: () => this.list({ kind: 'batches' }) }, I.allAssumptions(assumed.total))) : null);
  }

  // Suggested Edges counted per layer pair (`relations.suggestedPairs` of the answer: the server counts them as
  // /api/edges does, largest first), CARD_ROWS pairs, the rest in words. They are listed and decided in the
  // Review tab: "All ›" opens it (no number: the Review tab is not a list with a total).
  suggestedCard(d) {
    const total = d.relations.totals.suggested;
    if (!total) return null;
    const card = this.card('span12', `${S.ov.issues.suggestedTitle} ${total}`, S.ov.issues.suggestedSub, null,
      this.suggestedPairs(d),
      h('p', { class: 'note' }, S.ov.issues.decideNote),
      h('p', { class: 'allrow' }, h('button', { type: 'button', class: 'link', dataset: { act: 'review' }, onclick: () => this.openReview() }, S.ov.allReview)));
    card.dataset.card = 'suggested';
    return card;
  }

  // The pair bars, on one scale; pairs past the first CARD_ROWS are counted in one line.
  suggestedPairs(d) {
    const found = d.relations.suggestedPairs || { pairs: [], morePairs: 0, moreEdges: 0 };
    const top = capped(found.pairs);
    if (!top.length) return null;
    const over = found.pairs.slice(CARD_ROWS);
    const morePairs = (found.morePairs || 0) + over.length;
    const moreEdges = (found.moreEdges || 0) + over.reduce((n, g) => n + g.count, 0);
    const max = Math.max(1, ...top.map((g) => g.count));
    const layer = (l) => [h('i', { style: { '--c': layerVar(l) }, 'aria-hidden': 'true' }), this.layerNames[l] || l];
    return [h('div', { class: 'pairs' }, top.map((g) => [
      h('div', { class: 'p', title: S.ov.issues.group(g.from, g.to, g.count) }, layer(g.from),
        g.from === g.to ? h('span', { class: 'arrow' }, S.ov.issues.within) : [h('span', { class: 'arrow' }, '→'), layer(g.to)]),
      h('div', null, h('div', { class: 'b', style: { width: `${(100 * g.count) / max}%` } })),
      h('div', { class: 'v' }, String(g.count))])),
    morePairs ? h('p', { class: 'note' }, S.ov.issues.restPairs(morePairs, moreEdges)) : null];
  }

  recentCard(d, cli) {
    this.recentBox = h('div', null);
    const card = this.card('span5', S.ov.recent, null, cli.log, this.recentBox);
    card.dataset.card = 'changes';
    this.recentCli = card.querySelector('h4 .cli');
    this.paintRecent();
    return card;
  }

  // The newest ChangeSets: CARD_ROWS rows of the list `changes` (loadRecent), each opening its ChangeSet Focus,
  // and "All N ›" opening the list. A ChangeSet that failed, was rolled back or has no journal says so in words.
  paintRecent() {
    if (!this.recentBox) return;
    const recent = this.recent;
    // The command (`inspan log --limit CARD_ROWS`) prints the card's rows only while every entry of the history has a
    // record file, which is when the list's own head names a command (gui_history.changes_entries): else it is hidden.
    if (this.recentCli) this.recentCli.hidden = !(recent && recent.head && recent.head.cli);
    if (!recent) return clear(this.recentBox, h('p', { class: 'note', role: 'status' }, S.ov.recentLoading));
    if (recent.error) return clear(this.recentBox, errorBox(recent.error));
    const rows = capped(recent.rows);
    const all = this.allRow(recent.total, () => this.list({ kind: 'changes' }), S.ov.allChanges);
    if (!rows.length) return clear(this.recentBox, h('p', { class: 'note' }, S.none), all);
    clear(this.recentBox, h('ul', { class: 'recent' }, rows.map((c) => {
      const text = (c.trigger && (c.trigger.reason || c.trigger.targetId)) || c.id;
      const state = c.status === 'failed' ? 'failed' : c.executionStatus !== 'committed' ? c.executionStatus : null;
      return h('li', null, h('span', { class: 'time' }, localTime(changeTime(c))),
        h('span', null, this.focusButton('change', c.id, text, `${c.id}\n${text}`), state ? h('span', { class: 'note' }, ` · ${S.ov.execution[state] || state}`) : null));
    })), all);
  }

  // The full figures, folded away and built when first opened: relation table, impact reach, checks and
  // code-link counts. A number of the checks and the implementation card opens a list only when it is the
  // total of the item's list (`items` of the answer): a number Core counted another way promises no list.
  detailCards(d, cli) {
    const sets = d.items || {};
    const opens = (n, item) => (n > 0 && n === sets[item] ? () => this.openItem(item) : null);
    const r = d.relations;
    const relations = this.card('span4', S.ov.relations, null, cli.edges,
      h('div', { class: 'stat' },
        this.stat(r.totals.confirmed, 'confirmed', { tone: 'ok' }),
        this.stat(r.totals.suggested, 'suggested', { tone: r.totals.suggested ? 'warn' : '',
          onclick: () => this.openReview() }),
        this.stat(r.totals.rejected, 'rejected')),
      table(['type', 'confirmed', 'suggested', 'rejected'], Object.entries(r.byType).map(([type, row]) =>
        [h('code', null, type), String(row.confirmed), String(row.suggested), String(row.rejected)]), [1, 2, 3]),
      h('p', { class: 'note' }, `${S.ov.watchPaths} ${r.watchPaths.withPaths} / ${r.watchPaths.total}`));

    const impact = this.card('span4', S.ov.impact, `${S.ov.impactSub} ${d.options.topImpact}`, cli.impact,
      d.impact.items.length ? table(['Node', S.ov.candidates, S.ov.maxDepth], d.impact.items.map((n) => [
        h('button', { type: 'button', class: 'link', onclick: () => this.openNode(n.id, 'impact') },
          h('span', { class: 'pill layer', style: { '--c': layerVar(n.layer), '--ct': layerTextVar(n.layer) } }, n.layer), ' ', h('span', { class: 'key' }, n.key), ' ', n.title),
        String(n.candidates), String(n.maxDepth)]), [1, 2]) : h('p', { class: 'note' }, S.none),
      d.impact.more ? h('p', { class: 'note' }, S.ov.moreImpact(d.impact.more)) : null);

    const c = d.checks;
    const findings = c.qualityFindings.warning + c.qualityFindings.info;
    const checks = this.card('span4', S.ov.checks, null, cli.validate,
      h('div', { class: 'stat grid2' },
        this.stat(c.validationErrors, S.ov.validationErrors, { tone: c.validationErrors ? 'err' : 'ok' }),
        // As `inspan validate` (the command on this card) counts them: the per-Node schema lines are one warning.
        this.stat(d.validation.foldedWarnings ?? c.validationWarnings, S.ov.validationWarnings, { tone: c.validationWarnings ? 'warn' : '' }),
        this.stat(c.cycles.length, S.ov.cycles, { tone: c.cycles.length ? 'warn' : '' }),
        this.stat(c.isolatedNodes, S.ov.isolated, { tone: c.isolatedNodes ? 'warn' : '', onclick: opens(c.isolatedNodes, 'isolated') }),
        // Quality is not computed while a record is broken (not_checked): no count, not a zero.
        d.quality.status === 'not_checked' ? this.stat(S.ov.notChecked, S.ov.findings, { tone: 'warn' })
          : this.stat(findings, S.ov.findings, { tone: findings ? 'warn' : '', onclick: opens(findings, 'findings') }),
        this.stat(c.nodesWithoutContentSchema, S.ov.withoutSchema, { tone: c.nodesWithoutContentSchema ? 'warn' : '',
          onclick: opens(c.nodesWithoutContentSchema, 'withoutSchema') })),
      d.validation.errors.length ? h('ul', { class: 'errors' }, d.validation.errors.slice(0, ERRORS_SHOWN).map((e) => h('li', null, e))) : null);

    const im = d.implementation;
    const obs = im.observations.counts;
    const cov = im.coverage;
    // "with / all": the number its list holds is the difference, the Nodes without (noCode, noTests).
    const withoutImpl = cov.implementationNodes - cov.withImplements;
    const withoutVerify = cov.specNodes - cov.specsWithVerifies;
    // The first CARD_ROWS rows of the table (implementation-layer Nodes and Nodes with code or tests); `tableRows` counts them all.
    const implRows = capped(im.nodes.filter((n) => n.implementationLayer || n.implements.length || n.verifies.length));
    const implTotal = Math.max(im.tableRows ?? 0, implRows.length);
    const drift = im.drift.status === 'not_checked' ? S.ov.notChecked
      : im.drift.git && im.drift.git.status !== 'available' ? `${driftWord(im.drift.status)} · ${S.ov.noGit}` : driftWord(im.drift.status);
    const impl = this.card('span8', S.ov.impl, S.ov.implLayers(im.layers.join('·')), cli.artifacts,
      h('div', { class: 'stat' },
        this.stat(im.artifacts.files, S.ov.files),
        this.stat(im.artifacts.units, im.units.status === 'checked' && im.units.missing
          ? `${S.ov.units(im.artifacts.filesWithUnits)} · ${S.ov.unitsMissing(im.units.missing)}` : S.ov.units(im.artifacts.filesWithUnits),
        { tone: im.units.status === 'checked' && im.units.missing ? 'warn' : '' }),
        this.stat(`${cov.withImplements} / ${cov.implementationNodes}`, confirmedLabel(S.ov.withImplements, cov.withConfirmedImplements, cov.withImplements), {
          tone: sets.noCode ? 'warn' : 'ok', onclick: opens(withoutImpl, 'noCode'), title: S.ov.missing(S.ov.withImplements) }),
        this.stat(`${cov.specsWithVerifies} / ${cov.specNodes}`, confirmedLabel(S.ov.withVerifies, cov.specsWithConfirmedVerifies, cov.specsWithVerifies), {
          tone: sets.noTests ? 'warn' : 'ok', onclick: opens(withoutVerify, 'noTests'), title: S.ov.missing(S.ov.withVerifies) }),
        this.stat(obs.current || 0, S.ov.observedCurrent, { tone: 'ok' }),
        this.stat((obs.changed || 0) + (obs.missing || 0), S.ov.changedMissing, { tone: (obs.changed || obs.missing) ? 'warn' : '' }),
        this.stat(obs.unobserved || 0, S.ov.unobserved),
        this.stat(drift, S.ov.drift, { tone: im.drift.status === 'drift' ? 'warn' : im.drift.status === 'clean' ? 'ok' : '' })),
      h('div', { class: 'tablewrap impltable' }, table(['Node', 'implements', 'verifies', S.ov.latestRun],
        implRows
          .map((n) => [h('button', { type: 'button', class: 'link', onclick: () => this.openNode(n.id, 'code') },
            h('span', { class: 'key' }, n.key), ' ', n.title),
          n.implements.length ? boundFiles(n.implements, n.suggestedImplements) : '-',
          n.verifies.length ? boundFiles(n.verifies, n.suggestedVerifies) : '-',
          n.layer !== 'L6' ? '' : n.latestTestRun
            ? h('span', { class: `badge plain ${n.latestTestRun.outcome === 'passed' && n.latestTestRun.freshness === 'current' ? 'ok' : 'warn'}` },
              S.ov.runState(n.latestTestRun.outcome, n.latestTestRun.freshness))
            : this.runsChecked || !n.verifies.length ? h('span', { class: 'note' }, S.noRuns) : this.runsUnchecked()]))),
      implTotal > implRows.length ? h('p', { class: 'note' }, S.ov.implShown(implRows.length, implTotal)) : null,
      h('p', { class: 'note' }, S.codeNote));

    return [relations, impact, checks, impl];
  }
}
