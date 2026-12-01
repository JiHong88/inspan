// The Review tab (#review): the suggested Edges a person confirms, rejects or defers. Lanes on the
// left (GET /api/review/summary), the queue in the centre in the order and the pages the server gives
// (GET /api/find?kind=suggested_edges; nothing is sorted here), the evidence of the selected Edge in
// the details panel's edit slot (GET /api/review/edges/{id}) and, at the bottom, the tray with the
// decisions chosen so far. Those decisions are a draft kept in this browser (localStorage, one per
// project) until the person sends them: [Prepare batch] sends the confirms, rejects and reopens
// (POST /api/review/sessions) and [Save defers] the defers and undefers (POST /api/review/defers), on a
// server started with `inspan gui` (not `--read-only`). A prepared batch is shown as a card with the two lines to copy
// (review-batch.mjs); approving and applying it happens in a terminal, never here.
//
// The screen is one class whose methods stand in modules by part: the decisions (review-decisions.mjs), the
// evidence (review-evidence.mjs), the tray (review-tray.mjs), the batches and their cards (review-sessions.mjs)
// and the requests that write (review-writes.mjs); its rules without a screen are in review-rules.mjs.
import { api, latest } from './api.mjs';
import { clear, errorBox, h, keyLetter, layerVar, localTime } from './dom.mjs';
import { DetailPanel } from './detail.mjs';
import { focusAddress } from './focus.mjs';
import { S } from './i18n.mjs';
import { blockedWords, stateBadge } from './review-batch.mjs';
import { EXPECTS, LISTS, PAGE, SEEK_PAGES, adrift, draftKey, draftRead, draftReplaces, draftedPairCycle, edgeName, hubGroups, isReviewAddress, laneParts, layerPill, listOf,
  listParams, parseReviewRoute, resolveScope, reviewAddress, reviewRoute, toggles, topLane, whyWords } from './review-rules.mjs';
import { ReviewDecisions } from './review-decisions.mjs';
import { ReviewEvidence } from './review-evidence.mjs';
import { ReviewTray } from './review-tray.mjs';
import { ReviewSessions } from './review-sessions.mjs';
import { ReviewWrites } from './review-writes.mjs';

// What the other modules of the page and the tests import from here.
export { CHECK_AT_ONCE, CHECK_DEFERS, DRAFT_KEY, EDGE_TYPES, EVIDENCE_KEPT, EVIDENCE_REST_MS, HELD_PAGES, LISTS, LIST_CAP, LIST_FOLD, LOST_PAGES, NOTE_MAX, PAGE, SEEK_PAGES,
  SIDE_VIEWS, STORED_MAX, clampNote, draftCheck, draftCounts, draftKey, draftRead, draftReplaces, draftSettle, draftStale, draftWrite, draftedPairCycle, entryNames, hubGroups,
  isReviewAddress, laneParts, listParams, parseReviewRoute, reachValue, resolveScope, reviewAddress, reviewRoute, toggles, topLane, whyWords } from './review-rules.mjs';

const KEYS = { c: 'confirm', r: 'reject', d: 'defer' };

// --- the browser's own parts, which a test replaces by stand-ins (tests/review.test.mjs runs these too) ---

// Where the draft is kept: it has to outlive the tab and the browser's restart, so not sessionStorage.
export function browserStorage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

// The page's address as the screen uses it: read, add an entry (the viewer chose something here),
// rewrite in place (an address that could not be shown as written).
export function browserAddress() {
  return {
    read: () => location.hash,
    push: (hash) => { if (location.hash !== hash) history.pushState(null, '', hash); },
    replace: (hash) => history.replaceState(null, '', hash),
    port: () => location.port,
  };
}

export const clock = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) };

// Tells `heard(event)` when another window of this address changed localStorage (the browser's
// "storage" event: it is not sent to the window that wrote).
export function browserStorageEvents(heard) {
  window.addEventListener('storage', heard);
}

// Whether the window is so narrow that the lanes, the list and the evidence show one at a time
// (app.css switches at the same width).
export function browserNarrow() {
  return typeof matchMedia === 'function' && matchMedia('(max-width: 1023px)').matches;
}

// Whether an Edge shows its impact pill (flags): the Nodes its confirmation would add to the hub's impact.
const gainShown = (edge) => edge.gain > 0;

// An IME is putting a syllable together: the key belongs to it (`isComposing`; before the composition
// starts some browsers send the key "Process" or the keyCode 229 instead).
const composing = (event) => Boolean(event.isComposing) || event.key === 'Process' || event.keyCode === 229;

function nodeEnd(node) {
  return h('span', { class: 'rv-node', title: `${node.layer} · ${node.type} · ${node.lifecycle}` },
    h('span', { class: 'rv-nkey' }, h('span', { class: 'dot', style: { background: layerVar(node.layer) }, 'aria-hidden': 'true' }),
      h('span', { class: 'key' }, node.key)), ' ', h('span', { class: 'rv-ntitle' }, node.title));
}

// Where a row's arrow points: the hub, by its key alone, in the style the key of the from Node has. The
// hub's layer and title stand in the head of the group, which is several lines up for the later rows of
// a hub: the title is the tooltip here, and a screen reader is told it.
function hubEnd(node) {
  return h('span', { class: 'rv-to', title: node.title }, h('span', { 'aria-hidden': 'true' }, '→ '), h('span', { class: 'key' }, node.key),
    h('span', { class: 'sr-only' }, ` ${node.title}`));
}

// A Node of a narrowed list by its key and title, from a row of the page shown that has it at one end, else
// from the names an opener gave (`names`, ReviewScreen.knowNames); its ID when neither has it.
function nodeName(shown, id, names = new Map()) {
  const row = shown ? shown.items.find((item) => item.from.id === id || item.to.id === id) : null;
  const node = row ? (row.from.id === id ? row.from : row.to) : null;
  return node ? `${node.key} ${node.title}` : names.get(id) || id;
}

const NAMES_KEPT = 64; // the names of Nodes an opener gave that the tab keeps, the latest

export class ReviewScreen {
  // tab: the top-bar button that carries the number left. project(): the project facts of the page
  // (wiring.mjs projectFacts). isOpen(): whether this tab is the one on screen now. openNode(id): show
  // a Node in the first tab (Connections). openAddress(hash): go to an address of another tab (the way
  // back from the review entry of a break to its reach). onFailure(error): a read failed (the page reads its status at once for a
  // failure that passes by itself). onWrite(): a request of this tab that writes is over, whatever came of it
  // (an answer that never came may have written too): what other tabs count from the work folder is no
  // longer what they show. request, storage, nav, timers and storageEvents are the browser's
  // own unless a test passes its stand-ins; `narrow()` says whether one column shows at a time; `copier`
  // is how a command of a batch card is copied ({write, select} of review-batch.mjs copyOrSelect).
  constructor(root, { tab = null, project = () => null, isOpen = () => true, openNode = () => {}, openAddress = () => {}, toast = () => {},
    onFailure = () => {}, onWrite = () => {}, request = api, storage = browserStorage(), nav = browserAddress(), timers = clock, storageEvents = browserStorageEvents,
    narrow = browserNarrow, copier = undefined } = {}) {
    Object.assign(this, { root, tab, project, isOpen, openNode, openAddress, toast, onFailure, onWrite, request, storage, nav, timers, narrow, copier });
    this.scope = { kind: 'top' };
    this.names = new Map(); // Node ID -> "KEY title", given by the openers of addresses that name Nodes (knowNames)
    this.offset = 0;
    this.shrunk = false; // the list was shorter than the page asked for and its last page is being read instead
    this.pagerHeld = null; // the pager button that had the keyboard when it turned the page
    this.rowWaits = false; // the list keeps the keyboard for the row that is selected when its rows are here (readList)
    this.pagerList = null; // the list (listOf) of the page the pager was drawn for
    this.pagerWaiting = false; // another page of that list is being read: a press on the pager does nothing
    this.generation = 0; // counts the readings of the model; an answer to an earlier reading is dropped
    this.summary = null; // the result of /api/review/summary
    this.summaryGen = -1; // the reading `summary` belongs to
    this.summaryAsking = null;
    this.summaryError = null;
    this.page = null; // {key, params, result, gui}: the page the list shows
    this.listAsking = null;
    this.listError = null; // {key, error}
    this.rows = new Map(); // Edge id -> what is drawn for it: {row, el, open, group, update}
    this.drawnParams = null; // the params of the list the list box shows (drawList)
    this.selected = null; // the Edge whose evidence and note are shown
    this.shown = null; // {edge, update}: the evidence on screen
    this.evidence = new Map(); // Edge id -> answer of /api/review/edges/{id}, for this reading of the model
    this.evidenceFor = null; // the Edge the evidence panel shows (its answer or its failure)
    this.evidenceAsking = null;
    this.rest = null;
    this.draft = new Map();
    this.draftFor = null; // the storage key the draft was read from
    this.saved = true; // false: the browser refused to store the draft
    this.stale = false; // the browser refused and an older draft is still stored
    this.notes = new Map(); // Edge id -> the note of a decision that was taken back, kept while the page lives
    this.known = new Map(); // Edge id -> {revision, status}: the newest the server showed of an Edge in this reading
    this.lanes = new Map(); // Edge id -> its lane, as a row or an Edge answer of this reading gave it (never one from storage)
    this.absent = new Set(); // Edge ids the server said it does not have, in this reading
    // Edge id -> 'ok' | 'changed' | 'gone': how the drafted decision on an Edge stands against what this
    // reading showed of it (`known`, `absent`). Only recheck() sets it, for an Edge one of the two holds, and
    // it is only read for a drafted Edge: a decision, or a draft taken from the storage, is judged anew, and
    // the state of a decision that was taken back is left where it is.
    this.checks = new Map();
    this.unchecked = new Set(); // drafted Edges whose check failed in this reading
    this.verify = null;
    this.folds = { related: false, done: false };
    this.clearArmed = false;
    this.serial = 0;
    this.sessions = null; // {key, result}: the page of the list of batches on screen
    this.sessionsOffset = 0;
    this.sessionsAsking = null;
    this.sessionsError = null; // {key, error}
    this.shownCard = null; // {key, id, payload}: the card of the batch on screen
    this.cardAsking = null;
    this.cardError = null; // {key, error}
    this.armed = false; // the card's [Abandon] asked its question and waits for the answer
    this.cardNotice = null; // what a refused abandon said (review-batch.mjs refusalOf)
    this.posting = null; // 'prepare' | 'defers' | 'abandon': the one request of the tab that writes, while it is on its way
    this.sending = new Map(); // Edge id -> the entry as it was sent, while that request is on its way: its decision and its note are locked
    this.checking = false; // no answer came to that request and the work folder is being read again
    this.refused = null; // what the last [Prepare batch] or [Save defers] was refused with
    this.replaces = null; // {id, edgeIds, leftOut}: the batch the next [Prepare batch] replaces ([Prepare again] set it)
    this.sentChanged = null; // the defers another window changed while they were being recorded (review-batch.mjs changedAfter)
    this.cardChanged = new Map(); // session id -> the decisions another window changed while that batch was being prepared
    // Edge id -> {id, state, decision}: the batch that holds an Edge, as far as this reading of the work
    // folder showed (a row of the batched list, a card, a refusal). A drafted decision on such an Edge is
    // not sent, unless that batch is the one being replaced (standing).
    this.heldBy = new Map();
    this.heldRead = -1; // the reading for which the batched list was read to fill `heldBy`
    this.heldDue = false; // the viewer moved to a list while a drafted decision stood "in another batch": the batched list is read once more
    this.checked = { gen: -1, batch: 0, defers: 0 }; // how many drafted Edges the check of a reading asked about
    this.skipped = 0; // drafted Edges that check left to the server
    this.batches = null; // the ids of the batches this window has seen, or null before its first list of them
    this.visit = 0; // how often the viewer moved to another place of the tab: the batches are read again when a move shows them
    this.seek = null; // {edgeId, route, pages}: a link of the tray is looking for its row in the list on screen
    this.signs = new Map(); // part of the tray -> what it was last drawn from: a part is drawn anew only when that changed
    this.unfolded = new Map(); // list of the tray -> all its lines are shown
    this.trayOpen = false; // the viewer unfolded the tray of a narrow window (drawFold)
    this.noteFitted = null; // {edgeId, removed, cut}: what was taken from the text last put into the note field
    this.composingNote = false; // an IME is putting a syllable together in the note field
    this.noteOwner = null; // the Edge whose note the field's text is (drawNote), null while the field is switched off
    this.noteMoved = false; // the field was given to another Edge under an open syllable: what that syllable ends as is not stored
    this.noteParked = false; // the field has the keyboard and no decision to write to: it is read-only until the keyboard leaves it (drawNote)
    this.laneAsking = null; // the list whose rows are being read for [Defer the whole lane]
    // Settles when the first list asked for has its answer, or when none will be asked for (listed).
    this.listed = new Promise((resolve) => { this.firstListHere = resolve; });
    this.build();
    this.useProject();
    storageEvents((event) => this.storageChanged(event));
  }

  // --- skeleton: built once, filled by the draw methods ---------------------------------------------
  build() {
    this.paneButtons = ['lanes', 'list', 'evidence'].map((name) => h('button', { type: 'button', dataset: { pane: name },
      'aria-pressed': 'false', onclick: () => this.setPane(name) }, S.review.panes[name]));
    this.lanesTotal = h('span', { class: 'sub' });
    this.lanesBox = h('div', { class: 'rv-lanebody scroll', tabindex: '-1', onkeydown: (event) => this.laneKeys(event) });
    // The lists of the tab in one row above the lanes, each with its count: the queue, the batches, the
    // deferred and the rejected Edges. One stop for Tab; the arrow keys walk the row.
    this.entryCounts = new Map();
    this.entryButtons = new Map(LISTS.map((name) => [name, this.entryButton(name)]));
    this.entriesBox = h('div', { class: 'rv-entries', role: 'group', 'aria-label': S.review.lists, onkeydown: (event) => this.entryKeys(event) },
      [...this.entryButtons.values()]);
    this.lanesCol = h('nav', { class: 'rv-lanes', 'aria-label': S.review.lanes }, this.entriesBox,
      h('h3', { class: 'colhead' }, S.review.lanes, ' ', this.lanesTotal), this.lanesBox);
    this.listHead = h('div', { class: 'rv-listhead' });
    this.listBox = h('div', { class: 'rv-list scroll', tabindex: '-1', onkeydown: (event) => this.listKeys(event) });
    this.prevButton = h('button', { type: 'button', class: 'small', onclick: () => this.turn(-1) }, S.review.prev);
    this.nextButton = h('button', { type: 'button', class: 'small', onclick: () => this.turn(1) }, S.review.next);
    this.pageLabel = h('span', { class: 'sub', role: 'status' });
    this.pager = h('div', { class: 'rv-pager', hidden: true }, this.prevButton, this.pageLabel, this.nextButton);
    // The batches stand above the Edges they hold (the batched list); the card of one batch takes the
    // place of the list, and of the evidence beside it.
    this.sessionsBox = h('section', { class: 'rv-sessions', 'aria-label': S.review.batch.list, tabindex: '-1', hidden: true,
      onkeydown: (event) => this.sessionKeys(event) });
    this.cardBox = h('div', { class: 'rv-card scroll', tabindex: '-1', hidden: true });
    this.center = h('section', { class: 'rv-center', 'aria-label': S.review.list }, this.listHead, this.sessionsBox, this.listBox, this.pager, this.cardBox);
    // The evidence panel is the edit slot of a details panel (detail.mjs editSlot).
    this.evidenceBox = h('section', { class: 'edit-slot rv-evidence', 'aria-label': S.review.evidence, tabindex: '-1',
      onkeydown: (event) => this.evidenceKeys(event) });
    const detailRoot = h('div', { class: 'col', id: 'rv-detail' });
    this.detail = new DetailPanel(detailRoot, { onNavigate: this.openNode, toast: this.toast, idPrefix: 'rv-', slot: this.evidenceBox });
    this.side = h('div', { class: 'rv-side' }, detailRoot);
    this.tray = h('footer', { class: 'rv-tray', 'aria-label': S.review.tray });
    this.buildTray();
    clear(this.root, h('nav', { class: 'rv-panes', 'aria-label': S.panels }, this.paneButtons),
      h('div', { class: 'rv-body' }, this.lanesCol, this.center, this.side), this.tray);
    this.setPane('list');
    this.drawLanes();
    this.drawListHead();
    this.drawEvidenceEmpty();
    this.drawTray();
  }

  // The tray: what the draft is about (notices and lists, each bounded and with its own scroll), and under
  // them the one row that is always in sight: the counts, the note and the buttons that send. The parts
  // are built once; a list is drawn anew only when what it shows changed (trayList), so a button of the
  // tray is the same element from the moment the pointer goes down on it to the moment it comes up.
  buildTray() {
    this.noticeBox = h('p', { class: 'rv-notice', role: 'status', hidden: true });
    this.blockedBox = h('div', { class: 'rv-blocked', role: 'note', hidden: true });
    this.countsBox = h('div', { class: 'rv-counts' });
    this.noteLabel = h('label', { for: 'rv-note' }, S.review.note);
    // No maxlength: the browser counts UTF-16 units there, the note is limited in characters (noteTyped).
    // While an IME puts a syllable together in the field (between compositionstart and compositionend) its
    // text is not written by the page: that would end the syllable where it stands. The note is fitted
    // when the syllable is done.
    this.noteField = h('textarea', { id: 'rv-note', rows: '2', 'aria-describedby': 'rv-note-said', oninput: (event) => this.noteTyped(event),
      oncompositionstart: () => { this.composingNote = true; this.noteMoved = false; }, oncompositionend: () => { this.composingNote = false; this.noteEnded(); },
      onblur: () => { this.composingNote = false; if (this.noteMoved) this.noteEnded(); if (this.noteParked) this.drawNote(); },
      onfocus: () => { this.noteMoved = false; } }); // (a syllable that was open before the field got the keyboard, or before a new one began, is over)
    this.noteCount = h('span', { class: 'sub rv-notecount' });
    // Under the field: what was taken from the text put in (characters a note cannot hold, the end of a
    // paste that was too long), or that the note is being sent.
    this.noteSaid = h('p', { class: 'note rv-notesaid', id: 'rv-note-said', 'aria-live': 'polite' });
    this.prepare = h('button', { type: 'button', class: 'primary rv-prepare', disabled: true, 'aria-describedby': 'rv-prepare-why',
      onclick: () => this.prepareBatch() }, S.review.prepare);
    this.prepareWhy = h('span', { class: 'note rv-preparewhy', id: 'rv-prepare-why' });
    this.saveDefers = h('button', { type: 'button', class: 'rv-savedefers', disabled: true, title: S.review.saveDefersTitle, 'aria-describedby': 'rv-defers-why',
      onclick: () => this.sendDefers() }, S.review.saveDefers(0));
    this.defersWhy = h('span', { class: 'note rv-preparewhy rv-deferswhy', id: 'rv-defers-why' });
    this.limitNote = h('p', { class: 'rv-limit', role: 'status', hidden: true });
    // "Clear draft" asks once more before it drops every decision.
    this.clearButton = h('button', { type: 'button', class: 'ghost small rv-clearbtn', hidden: true, onclick: () => this.armClear(true) }, S.review.clear);
    this.clearAsk = h('span', { class: 'rv-clearask', hidden: true });
    this.clearYes = h('button', { type: 'button', class: 'small rv-clearyes', hidden: true, onclick: () => this.clearDraft() }, S.review.clearYes);
    this.clearNo = h('button', { type: 'button', class: 'ghost small rv-clearno', hidden: true, onclick: () => this.armClear(false) }, S.review.clearNo);
    this.clearBox = h('span', { class: 'rv-clear' }, this.clearButton, this.clearAsk, this.clearYes, this.clearNo);
    // The lists of the draft's decisions that are not sent as they are: in another batch, to check again,
    // no longer in the queue; and how many the page left for the server to check.
    this.heldBox = h('div', { class: 'rv-traylist rv-heldbox', hidden: true });
    this.checkBox = h('div', { class: 'rv-traylist rv-tocheckbox', hidden: true });
    this.goneBox = h('div', { class: 'rv-traylist rv-gone', hidden: true });
    this.skippedNote = h('p', { class: 'note rv-skipped', role: 'status', hidden: true });
    this.sentBox = h('div', { class: 'rv-changed', role: 'status', hidden: true });
    // Which batch the next one replaces, with the decisions [Prepare again] left out.
    this.replaceHead = h('div', { class: 'rv-replacehead' });
    this.againList = h('div', { class: 'rv-traylist rv-againbox', hidden: true });
    this.replaceBox = h('div', { class: 'rv-replace', role: 'note', hidden: true }, this.replaceHead, this.againList);
    // What a refused request said stands last, directly above the buttons: the viewer decides there what
    // to do about it, and Tab leads from it to [Prepare batch] in a few presses.
    this.refusedHead = h('div', { class: 'rv-refusedhead' });
    this.refusedList = h('div', { class: 'rv-traylist', hidden: true });
    this.staleList = h('div', { class: 'rv-traylist', hidden: true });
    this.refusedSaid = h('div', { class: 'rv-refusedsaid' });
    this.refusedBox = h('div', { class: 'rv-refused', role: 'alert', tabindex: '-1', hidden: true }, this.refusedHead, this.refusedList, this.staleList, this.refusedSaid);
    this.trayNotes = h('div', { class: 'rv-traynotes' }, this.noticeBox, this.blockedBox, this.limitNote, this.replaceBox, this.sentBox, this.heldBox, this.checkBox,
      this.goneBox, this.skippedNote, this.refusedBox);
    this.unfold = h('button', { type: 'button', class: 'ghost small rv-unfold', 'aria-expanded': 'false', hidden: true, onclick: () => {
      this.trayOpen = !this.trayOpen;
      this.drawFold();
    } });
    clear(this.tray, this.trayNotes,
      h('div', { class: 'rv-trayrow' },
        h('div', { class: 'rv-traymain' }, h('h3', null, S.review.tray), this.countsBox, this.unfold),
        h('div', { class: 'rv-note' }, h('div', { class: 'rv-notehead' }, this.noteLabel, this.noteCount), this.noteField, this.noteSaid),
        h('div', { class: 'rv-actions' }, this.prepare, this.saveDefers, this.clearBox, this.prepareWhy, this.defersWhy)));
  }

  entryButton(name) {
    const count = h('span', { class: 'rv-entrycount' });
    this.entryCounts.set(name, count);
    return h('button', { type: 'button', class: 'rv-entry', tabindex: '-1', 'aria-current': 'false', dataset: { list: name }, title: S.review.entryTitle[name],
      onclick: () => this.pick(name === 'queue' ? { kind: 'top' } : { kind: 'view', view: name }) },
    h('span', { class: 'rv-entryname' }, S.review.entries[name]), ' ', count);
  }

  // ←/→, Home and End walk the row of lists; Enter or Space opens the one in focus.
  entryKeys(event) {
    const stops = [...this.entryButtons.values()];
    const index = stops.indexOf(event.target.closest ? event.target.closest('button') : null);
    const move = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: stops.length - 1 }[event.key];
    if (move === undefined || index < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const next = stops[Math.max(0, Math.min(stops.length - 1, move))];
    for (const stop of stops) stop.setAttribute('tabindex', stop === next ? '0' : '-1');
    next.focus();
  }

  // The server's `gui.edit` as it came: true on a server started with `inspan gui`,
  // false on one started with --read-only, absent on one that knows no such mode.
  get edit() {
    const facts = this.project();
    return facts ? facts.edit : undefined;
  }

  // The part of the centre that is on screen: the list, or the card of a batch.
  get centerPane() {
    return this.scope.kind === 'batch' ? this.cardBox : this.listBox;
  }

  // Under 1024 px one of the three columns shows at a time. The column that has the keyboard hands it to
  // the one that takes its place: this is decided before the change, because a browser still names the
  // hidden control as the focused one until its next frame and only then moves the focus to the page body.
  setPane(name) {
    const held = document.activeElement;
    const columns = { lanes: this.lanesCol, list: this.center, evidence: this.side };
    const leaving = this.narrow() && Boolean(held) && Object.entries(columns).some(([pane, column]) => pane !== name && column.contains(held));
    this.root.dataset.pane = name;
    for (const button of this.paneButtons) button.setAttribute('aria-pressed', String(button.dataset.pane === name));
    if (leaving) (name === 'evidence' ? this.evidenceBox : name === 'lanes' ? this.lanesBox : this.centerPane).focus();
  }

  // --- what is shown, and its address ---------------------------------------------------------------
  get route() {
    return reviewRoute(this.scope);
  }

  // The address of what the tab shows; app.mjs writes it when the tab is chosen.
  get address() {
    return reviewAddress(this.scope);
  }

  get fresh() {
    return this.summaryGen === this.generation;
  }

  // Opens what a #review address names (the parts after #review). An address that cannot be shown
  // as written shows the nearest thing that can, is rewritten to match, and a notice says what was
  // missing.
  openRoute(parts, { push = false } = {}) {
    const { scope, miss } = parseReviewRoute(parts);
    const before = this.route;
    this.useProject();
    this.setScope(scope, { push, miss });
    if (this.route !== before && this.scope.kind !== 'batch') this.refreshSummary(); // the viewer moved to a list (Back, Forward, a link)
    this.resume();
  }

  // The viewer chose a lane, a list, a batch or "the whole queue" here: a new entry in the history. The
  // keyboard goes along: a part of the centre that is hidden by the choice hands it to the part that
  // takes its place (showCenter), a column that a narrow window hides to the centre (setPane), and a
  // control that went with the choice (the head's button) leaves it to the centre too.
  pick(scope) {
    const held = document.activeElement;
    const had = Boolean(held) && held !== document.body;
    this.setScope(scope, { push: true });
    this.setPane('list');
    if (had && adrift()) this.centerPane.focus();
    if (scope.kind !== 'batch') this.refreshSummary(); // the viewer moved to a list: the numbers are read with it (a card has none)
  }

  setScope(scope, { push = false, miss = null } = {}) {
    const checked = this.fresh ? resolveScope(scope, this.summary.lanes) : { scope, miss: null };
    const said = miss || checked.miss;
    if (this.scope.kind === 'batch') this.cardLeft = this.scope.id; // the list of batches gives the keyboard back to this batch
    const from = this.route;
    this.scope = checked.scope;
    if (this.route !== from) {
      this.visit += 1; // the viewer moved: what the work folder holds is read with it (readingKey)
      // A batch that held a drafted Edge may be closed by now (another window, another profile, a terminal):
      // with the next list the viewer moves to, the page reads once more which Edges the batches hold (readHeld).
      if (this.apart().held.length) this.heldDue = true;
    }
    this.offset = 0;
    this.sessionsOffset = 0;
    this.armed = false; // a question asked on a card is not carried to another place
    this.cardNotice = null;
    this.pagerHeld = null; // another list: its pager is not the one that was pressed
    this.seek = null; // nor is a row looked for in it
    if (said) this.normalise(said);
    else if (push) this.nav.push(this.address);
    this.markLanes();
    this.sync();
  }

  // The summary is here (or the tab is shown again): a lane or pair the model has no Edge for gives
  // way to the nearest thing that is there.
  settleScope() {
    if (!this.fresh || !this.isOpen()) return;
    const { scope, miss } = resolveScope(this.scope, this.summary.lanes);
    if (!miss) return;
    this.scope = scope;
    this.offset = 0;
    this.normalise(miss);
  }

  // Rewrites the address to what is shown and says what was missing. Only an address of this tab:
  // another tab's address is never written or commented on from here, whoever calls.
  normalise(miss) {
    if (!isReviewAddress(this.nav.read())) return;
    this.nav.replace(this.address);
    const said = miss ? S.review.routeMiss[miss] : null;
    if (said) this.toast(typeof said === 'function' ? said(S.review.routeShown[this.scope.kind]) : said, 'info');
  }

  // --- reading ----------------------------------------------------------------------------------------
  // The viewer opened the tab: read what is missing, keep what is there. `force`: read everything again.
  show(force = false) {
    if (force) return this.reload();
    this.useProject();
    this.askFailedAgain();
    this.settleScope();
    this.markLanes();
    this.sync();
    this.resume();
    return undefined;
  }

  // A pane that failed is asked for once more when the viewer opens the tab, as every other tab does.
  // While the tab was closed the page's return to OK did not count its error boxes (wiring.mjs
  // failedPanes), so nothing else would read them again. One that fails again keeps its box and its
  // [Try again] until the tab is opened anew: nothing asks in a loop.
  askFailedAgain() {
    this.summaryError = null;
    this.listError = null;
    this.sessionsError = null;
    this.cardError = null;
    if (!this.shown && this.evidenceFor !== null) this.evidenceFor = null; // the evidence panel shows an error box: resume() asks
  }

  // The tab is on screen (again) with its list: the evidence of the selected row, when its answer
  // was dropped while the tab was away, and the drafted Edges not compared with the model yet. A
  // list that is still on its way does both when it is here.
  resume() {
    if (!this.listShown()) return;
    const waited = this.rest !== null || this.evidenceAsking === this.selected; // the rest of the cursor, or an answer on its way
    if (this.selected && !waited && this.evidenceFor !== this.selected) this.wantEvidence(true);
    this.verifyDrafts();
  }

  // Whether the list on screen is the one wanted (or nothing is left to list); for a batch, its card.
  listShown() {
    if (this.scope.kind === 'batch') return Boolean(this.shownCard) && this.shownCard.key === this.cardKey();
    const target = this.target();
    return target.params ? Boolean(this.page) && this.page.key === this.wantedKey() : Boolean(target.none);
  }

  // The page read the model again ("model changed", a retry after a failure). The number on the tab
  // is read at once; the list when the tab is open, otherwise when it is shown. The draft stays:
  // each decision is compared again with the Edge as it is now.
  reload() {
    this.generation += 1;
    this.evidence.clear();
    this.known.clear();
    this.lanes.clear();
    this.absent.clear();
    this.checks.clear();
    this.unchecked.clear();
    this.heldBy.clear();
    this.skipped = 0;
    this.summaryError = null; // a summary that failed is asked for again with everything else
    this.refused = null; // what was refused was refused on the reading before: each decision is judged anew
    this.armed = false;
    this.cardNotice = null;
    this.useProject();
    this.sync();
  }

  // The work folder changed (a batch was prepared or abandoned, defers were recorded), not the model:
  // the number on the tab is read at once, the list and the batches when they are on screen, and never
  // from an answer of before. What this reading showed of each Edge still stands, and so does the
  // evidence. `cardPayload`: the card the request answered with, which is the newest there is of its batch.
  // Which batch holds which Edge is read again with it.
  refreshWork(cardPayload = null) {
    this.generation += 1;
    this.summaryError = null;
    this.heldBy.clear();
    if (cardPayload) this.shownCard = { key: `${this.generation}:${cardPayload.result.id}`, id: cardPayload.result.id, payload: cardPayload };
    if (cardPayload && this.scope.kind === 'batch' && this.scope.id === cardPayload.result.id) this.drawCard();
    this.sync();
  }

  // The draft of the project the page shows, read when the project is first known or changes.
  useProject() {
    const facts = this.project();
    const key = facts && typeof facts.projectRoot === 'string' && facts.projectRoot ? draftKey(facts.projectRoot) : null;
    if (key === this.draftFor) return;
    this.draftFor = key;
    this.notes.clear(); // they were another project's
    this.refused = null;
    this.sentChanged = null;
    this.cardChanged.clear();
    this.batches = null;
    this.takeStored();
  }

  // The draft as it is stored now, compared with what this reading of the model showed of its Edges,
  // and drawn: the rows, the evidence, the tray.
  // A refusal goes when none of the decisions that were sent is left in the draft: it was about them.
  takeStored() {
    this.draft = this.draftFor ? draftRead(this.storage, this.draftFor) : new Map();
    this.replaces = this.draftFor ? draftReplaces(this.storage, this.draftFor) : null;
    this.saved = true;
    this.stale = false;
    if (this.refused && !this.refused.sent.some((edgeId) => this.draft.has(edgeId))) this.refused = null;
    for (const edgeId of this.draft.keys()) this.recheck(edgeId, { quiet: true });
    for (const drawn of this.rows.values()) drawn.update();
    if (this.shown) this.shown.update();
    this.drawTray();
  }

  // Another window of this project wrote its draft (or emptied the storage: `key` null). Both windows
  // write the whole draft, so the one that kept its own would overwrite the other's decisions with its
  // next one. This window takes what is stored instead: the two show the same draft, and each writes
  // the other's decisions back with its own. A window whose own draft could not be stored keeps it:
  // those decisions are nowhere else.
  storageChanged(event) {
    if (this.draftFor === null || !this.saved) return;
    if (event.key !== null && event.key !== this.draftFor) return;
    if (event.storageArea && event.storageArea !== this.storage) return; // sessionStorage, not the draft's
    const before = [...this.draft.keys()];
    this.takeStored();
    // Decisions left this window's draft: another window prepared or recorded them (or took them back,
    // which this window cannot tell apart). That is a change of the work folder: the numbers, the list on
    // screen and the list of batches when it is on screen are read again, once each, so that no count
    // stands over a list that contradicts it and no row can be decided whose Edge a batch holds by now.
    // Reading writes nothing to the storage, so the windows cannot set each other off; a storage event
    // that takes nothing out of the draft reads no list and no numbers (the check of the draft below asks
    // what it asks once per reading). (The batches are learned anew from those lists:
    // one of them that names a batch this window did not know does not have the numbers read a second time.)
    if (before.some((edgeId) => !this.draft.has(edgeId))) {
      this.batches = null;
      this.refreshWork();
    }
    if (this.listShown()) this.verifyDrafts(); // Edges the pages read so far did not show; a list on its way asks when it is here
  }

  sync() {
    this.count();
    if (this.isOpen()) this.readList();
    else this.firstListHere(); // another tab is open: no list is asked for now
  }

  // The number failed to come while another tab was open. Nothing on screen says so there, and count()
  // does not ask twice in one reading, so the page asks once more: when its status is OK again, and
  // when the viewer opens another tab (app.mjs). `countFailure` is the error code, or null.
  get countFailure() {
    return this.summaryError ? this.summaryError.code || 'ERROR' : null;
  }

  recount() {
    if (!this.summaryError) return;
    this.summaryError = null;
    this.count();
  }

  // The number on the tab (and the lanes), asked for once per reading of the model, whichever tab is open.
  count() {
    if (!this.fresh && this.summaryAsking !== this.generation && !this.summaryError) this.readSummary();
  }

  // The numbers alone are read again, in the reading that is on screen: the viewer moved between lists,
  // something named a batch this window did not know, another window took decisions out of the draft, or
  // the server was busy with another request of this GUI. Never on a timer, and one request at a time.
  // (Before the first summary of a reading is here there is nothing to read again: count() asks.)
  refreshSummary() {
    if (!this.fresh || this.summaryAsking === this.generation) return;
    this.readSummary();
  }

  readSummary() {
    const gen = this.generation;
    const again = this.fresh; // the numbers of this reading are on screen and are read once more
    this.summaryAsking = gen;
    this.summaryError = null;
    if (!this.summary) this.drawLanes();
    this.request('/api/review/summary', { signal: latest('review-summary') }).then((payload) => {
      if (gen !== this.generation) return; // the model was read again meanwhile: that reading has its own answer
      this.summaryAsking = null;
      this.summary = payload.result;
      this.summaryGen = gen;
      this.drawBadge();
      this.drawLanes();
      this.drawTray();
      this.settleScope();
      this.markLanes();
      this.sync();
      if (this.isOpen() && this.listShown()) this.verifyDrafts(); // which Edges the batches hold is asked once the numbers say there are any
    }, (error) => {
      if (gen !== this.generation) return; // (a request is only ever replaced by the one of a newer reading)
      this.summaryAsking = null;
      if (again && this.fresh) { // the numbers on screen stay: they were read in this reading, and the page says that a read failed
        this.onFailure(error);
        return;
      }
      this.summary = null;
      this.summaryGen = -1;
      this.summaryError = error;
      this.drawBadge();
      this.drawLanes();
      this.drawTray();
      if (this.isOpen()) this.readList();
      else this.firstListHere();
      this.onFailure(error);
    });
  }

  // What the list should show now: {params} (one page to ask for), {waiting} (the first lane is not
  // known before a summary is) or {none} (nothing is left in the queue). While the model is being
  // read again the first lane is the one of the summary before: when the new summary names another,
  // that answer is no longer the one wanted and the new first lane is asked for.
  target() {
    if (this.scope.kind === 'batch') return { card: true };
    if (this.scope.kind === 'top' && !this.summary) return { waiting: true };
    const params = listParams(this.scope, this.summary ? this.summary.lanes : [], this.offset);
    return params ? { params } : { none: true };
  }

  wantedKey() {
    const { params } = this.target();
    return params ? `${this.generation}:${JSON.stringify(params)}` : null;
  }

  // Which part of the centre is on screen: the list (with the batches above the batched one), or the
  // card of a batch, which takes the room of the evidence too.
  // The keyboard that stands in a part which is hidden now goes to the part that takes its place: the
  // card, the batches (the batch whose card was open), or the list. Whether it stands there is asked
  // before the part is hidden: a browser names a hidden control as the focused one until its next frame.
  showCenter() {
    const card = this.scope.kind === 'batch';
    const batches = this.scope.kind === 'view' && this.scope.view === 'batched';
    const held = document.activeElement;
    const leaving = Boolean(held) && [[this.listHead, card], [this.listBox, card], [this.pager, card], [this.cardBox, !card], [this.sessionsBox, !batches]]
      .some(([part, hides]) => hides && !part.hidden && part.contains(held));
    this.root.classList.toggle('rv-wide', card);
    this.root.classList.toggle('rv-batches', batches); // a narrow window scrolls the batches and the Edges they hold as one (app.css)
    this.listHead.hidden = card;
    this.listBox.hidden = card;
    if (card) this.pager.hidden = true;
    this.cardBox.hidden = !card;
    this.sessionsBox.hidden = !batches;
    if (card && this.root.dataset.pane === 'evidence') this.setPane('list'); // a card has no evidence beside it
    if (!leaving) return;
    if (card) this.cardBox.focus();
    else if (batches) this.focusBatch();
    else this.listBox.focus();
  }

  // The keyboard goes to the list of batches: to the batch whose card was open last when the page shown
  // has it, else to the batch that is the stop for Tab, else to the box.
  focusBatch() {
    const stops = [...this.sessionsBox.querySelectorAll('button.rv-session')];
    const wanted = stops.find((button) => button.dataset.session === this.cardLeft) || stops.find((button) => button.getAttribute('tabindex') === '0') || stops[0];
    for (const stop of stops) stop.setAttribute('tabindex', stop === wanted ? '0' : '-1');
    (wanted || this.sessionsBox).focus();
  }

  readList() {
    const target = this.target();
    this.showCenter();
    this.drawListHead();
    if (target.card) {
      this.readCard();
      return;
    }
    this.readSessions();
    if (!target.params) {
      this.page = null;
      const among = this.amongRows();
      this.dropRows();
      this.pagerWaits(null);
      this.listBox.setAttribute('aria-busy', String(Boolean(target.waiting) && !this.summaryError));
      clear(this.listBox, target.waiting ? (this.summaryError ? h('p', { class: 'empty' }, S.review.noLanes) : this.loading())
        : h('p', { class: 'empty' }, S.review.empty.top));
      if (among) this.listBox.focus(); // the row that had the keyboard went with the rest: the list keeps it
      if (target.none) this.verifyDrafts(); // no row will come: the drafted Edges are all elsewhere
      if (!target.waiting || this.summaryError) this.firstListHere(); // no list will be asked for
      return;
    }
    const params = JSON.stringify(target.params);
    const list = listOf(target.params);
    const key = `${this.generation}:${params}`;
    if ((this.page && this.page.key === key) || this.listAsking === key) return;
    if (this.listError && this.listError.key === key) return; // it failed: [Try again] or the page's recovery asks again
    this.listAsking = key;
    this.listError = null;
    this.listBox.setAttribute('aria-busy', 'true');
    // The same list read again (the model was reloaded) keeps its rows until the answer is here;
    // another lane or page starts empty, so nothing of the earlier one can be acted on meanwhile.
    if (!this.page || this.page.params !== params) {
      this.page = null;
      const among = this.amongRows();
      this.dropRows();
      this.pagerWaits(list);
      clear(this.listBox, this.loading());
      // The row that had the keyboard went with the rest (the lane on screen ran out after a write, Back
      // or Forward led to another list): the list keeps it, and hands it to the row that is selected
      // when the rows are here (drawList).
      if (among) {
        this.listBox.focus();
        this.rowWaits = true;
      }
    }
    this.request('/api/find', { params: target.params, signal: latest('review-list') }).then((payload) => {
      this.firstListHere();
      this.listArrived(key, params, list, payload);
    }, (error) => {
      if (error.code !== 'ABORTED') this.firstListHere(); // a request that gave way to a newer one: that one answers
      this.listFailed(key, error);
    });
  }

  // An answer acts only when it is still the one wanted: the same lane, the same page, the same
  // reading of the model, and this tab on screen. Any other is dropped; the list asks again when
  // the tab is shown.
  listArrived(key, params, list, payload) {
    if (this.listAsking === key) this.listAsking = null;
    if (key !== this.wantedKey() || !this.isOpen()) return;
    // The list got shorter than the page asked for (Edges were decided since): its last page that
    // has rows is read instead, once. A list that shrinks again meanwhile is shown as it comes.
    const { items, total, offset } = payload.result;
    if (!items.length && total > 0 && offset >= total && !this.shrunk) {
      this.shrunk = true;
      this.offset = Math.floor((total - 1) / PAGE) * PAGE;
      this.readList();
      return;
    }
    this.shrunk = false;
    this.page = { key, params, list, result: payload.result, gui: payload.gui };
    this.listError = null;
    this.listBox.setAttribute('aria-busy', 'false');
    this.noteRows(payload.result);
    this.drawList();
    this.drawListHead();
    this.drawPager();
    if (this.shown) this.shown.update();
    this.drawTray();
    if (this.seekRow()) return; // a link of the tray turned the page to find its row
    this.verifyDrafts();
  }

  // What a page of a list says of its Edges: each as the model has it now, and, in the batched list, the
  // batch that holds it. A first page that is the whole batched list is all there is to know of that: an
  // Edge it does not name is held by no batch, whatever the page knew before, and nothing more is asked.
  noteRows(result) {
    const whole = result.view === 'batched' && result.offset === 0 && result.items.length >= result.total;
    if (whole) this.heldBy.clear();
    for (const row of result.items) {
      if (row.session) this.heldBy.set(row.id, { id: row.session.id, state: row.session.state, decision: row.session.decision });
      this.noteEdge(row, { quiet: true });
    }
    if (whole) {
      this.heldRead = this.generation;
      this.heldDue = false;
      this.dropOverlaps();
    }
  }

  // The list on screen is the one a link of the tray opened to show one row (openEdge): the row is
  // selected when the page has it; else the next page is read, as far as the list goes and for SEEK_PAGES
  // pages at most. true: another page is on its way. A list that was read to its end does not hold the
  // row, and the page says so; a search that stopped at its bound says what it searched: the row may be
  // further on, and the viewer stands on the last page searched, whose pager goes on from there.
  seekRow() {
    const seek = this.seek;
    if (!seek || !this.page || this.page.key !== this.wantedKey()) return false;
    if (this.route !== seek.route) {
      this.seek = null;
      return false;
    }
    if (this.rows.has(seek.edgeId)) {
      this.seek = null;
      this.select(seek.edgeId, { now: true, focus: true });
      return false;
    }
    const { total, offset, items } = this.page.result;
    if (offset + items.length < total && seek.pages < SEEK_PAGES) {
      seek.pages += 1;
      this.offset = offset + PAGE;
      if (this.listBox.contains(document.activeElement)) this.listBox.focus(); // the rows go with their page: the list keeps the keyboard a row had
      this.readList();
      return true;
    }
    this.seek = null;
    const searched = offset + items.length;
    this.toast(searched < total ? S.review.seekBound(seek.pages + 1, searched, total) : S.review.seekMiss, 'info');
    return false;
  }

  // The list an Edge is in now, as far as this reading knows: the batches for an Edge a batch holds, the
  // rejected list for a rejected one, the deferred list for a decision made there, else the lane of the
  // queue the row was decided in. null: the Edge is in no list of the tab (confirmed, or gone), or the
  // entry does not say which lane it was in.
  scopeOf(entry) {
    if (this.heldBy.has(entry.edgeId)) return { kind: 'view', view: 'batched' };
    const known = this.known.get(entry.edgeId);
    const status = known ? known.status : EXPECTS[entry.decision];
    if (this.absent.has(entry.edgeId) || !['suggested', 'rejected'].includes(status)) return null;
    if (status === 'rejected') return { kind: 'view', view: 'rejected' };
    if (entry.decision === 'undefer') return { kind: 'view', view: 'deferred' };
    if (!entry.lane) return null;
    const { from, to, type } = laneParts(entry.lane);
    return { kind: 'lane', pair: `${from}-${to}`, type };
  }

  // A link of the tray: opens `scope` with the row of the Edge selected, also when that row stands on a
  // later page of the list.
  openEdge(edgeId, scope) {
    if (!scope) return;
    if (!(reviewRoute(scope) === this.route && this.rows.has(edgeId))) this.pick(scope);
    this.seek = { edgeId, route: this.route, pages: 0 };
    this.setPane('list');
    this.seekRow();
  }

  listFailed(key, error) {
    if (this.listAsking === key) this.listAsking = null;
    if (error.code === 'ABORTED' || key !== this.wantedKey() || !this.isOpen()) return;
    if (error.code === 'NOT_FOUND' && this.scope.kind === 'node') { // the Node of the address is not in the model
      this.scope = { kind: 'top' };
      this.offset = 0;
      this.normalise('node');
      this.markLanes();
      this.sync();
      return;
    }
    this.listError = { key, error };
    this.shrunk = false;
    this.page = null;
    this.dropRows();
    const turned = Boolean(this.pagerHeld) && (adrift() || document.activeElement === this.pagerHeld); // asked before the pager goes
    this.pagerWaits(null);
    this.listBox.setAttribute('aria-busy', 'false');
    // The way of the review entry of a break names a Node the model does not have, or the server refused
    // it: said in the list with the ways back, and no [Try again] (the same request is answered the same).
    if (this.scope.kind === 'reach' && (error.code === 'NOT_FOUND' || error.code === 'INVALID_INPUT')) {
      const ways = this.reachWays();
      clear(this.listBox, h('p', { class: 'empty rv-reachmiss' }, error.code === 'NOT_FOUND' ? S.review.reachMiss.node(this.scope.target, this.scope.node)
        : S.review.reachMiss.refused), h('p', { class: 'rv-ways' }, ways));
      if (turned) ways[0].focus();
      this.pagerHeld = null;
      this.drawListHead();
      return;
    }
    const retry = this.retryButton(() => {
      this.handOn(retry, this.listBox);
      this.listError = null;
      this.readList();
    });
    clear(this.listBox, errorBox(error), retry);
    if (turned) retry.focus(); // the page that was turned to did not come
    this.pagerHeld = null;
    this.drawListHead();
    this.onFailure(error);
  }

  retryButton(action) {
    return h('button', { type: 'button', class: 'retry rv-retry', onclick: action }, S.retry);
  }

  // [Try again] goes with its error box when it is pressed: the pane it stands in takes the keyboard
  // it had, so the focus is never left on the page body.
  handOn(button, pane) {
    if (document.activeElement === button) pane.focus();
  }

  loading() {
    return h('div', { class: 'loading', role: 'status' }, S.status.loading);
  }

  // The rows are gone and `list` is being read (null: no list is, or it failed). For another page of
  // the list the pager was drawn for (a page turn) the pager stays where it is: the keyboard stays on
  // the button that was pressed, and Tab goes on from there, however long the answer takes. Its
  // buttons say that they wait by aria-disabled and aria-busy, not by `disabled`: a browser takes the
  // keyboard from a button that is switched off. Any other list starts without a pager.
  // A pager that goes while one of its buttons has the keyboard hands it to the list.
  pagerWaits(list) {
    const turned = list !== null && !this.pager.hidden && this.pagerList === list;
    const held = !turned && !this.pager.hidden && this.pager.contains(document.activeElement);
    this.pager.hidden = !turned;
    this.pagerMark(turned);
    if (held) this.listBox.focus();
  }

  pagerMark(waiting) {
    this.pagerWaiting = waiting;
    for (const button of [this.prevButton, this.nextButton]) {
      for (const name of ['aria-disabled', 'aria-busy']) {
        if (waiting) button.setAttribute(name, 'true');
        else button.removeAttribute(name);
      }
    }
  }

  // Another page of the list. A press while a page is being read does nothing. The button that had the
  // keyboard is remembered for the cases in which the pager goes after all, or the button is switched
  // off, when the answer is here (listFailed, drawPager): the keyboard is then given on from it.
  turn(step) {
    if (this.pagerWaiting) return;
    const offset = Math.max(0, this.offset + step * PAGE);
    if (offset === this.offset) return;
    this.seek = null; // the viewer turns the pages now
    const button = step > 0 ? this.nextButton : this.prevButton;
    this.pagerHeld = document.activeElement === button ? button : null;
    this.offset = offset;
    this.readList();
  }

  dropRows() {
    this.rows = new Map();
    this.drawnParams = null; // the list box holds no list now: the next one drawn starts at its top
    this.drawFold(); // no row is left to decide
    if (this.selected === null) return;
    this.selected = null;
    this.timers.clear(this.rest);
    this.rest = null;
    this.drawEvidenceEmpty();
    this.drawNote();
  }

  // What the work folder holds is read once per reading of the page and per move of the viewer
  // (setScope): the list of batches. Another window
  // or a terminal may have changed the folder meanwhile, and the numbers are read on a move too.
  readingKey() {
    return `${this.generation}:${this.visit}`;
  }

  // --- the tab's number -------------------------------------------------------------------------------
  drawBadge() {
    if (!this.tab) return;
    const total = this.summary ? this.summary.total : null;
    // The number alone, as a count badge: a sign in front of the digits read as one of them.
    clear(this.tab, S.views.review, total === null ? null : [' ', h('span', { class: 'rv-badge' }, String(total))]);
    if (total === null) this.tab.removeAttribute('aria-label');
    else this.tab.setAttribute('aria-label', S.review.tabLabel(total));
    if (this.isOpen()) this.tab.scrollIntoView({ block: 'nearest', inline: 'nearest' }); // the number made the open tab wider than the bar showed
  }

  // --- lanes ------------------------------------------------------------------------------------------
  layerName(layer) {
    const facts = this.project();
    const name = facts && facts.layerNames ? facts.layerNames[layer] : '';
    return name ? `${layer} ${name}` : layer;
  }

  laneLabel(lane) {
    return [layerPill(lane.from), h('span', { class: 'arrow', 'aria-hidden': 'true' }, '→'), layerPill(lane.to), h('code', null, lane.type)];
  }

  // The lanes in the server's order: those with rows left first, the related_to ones folded under
  // them, the finished ones folded last. Each part keeps the order it came in. The lanes are drawn anew
  // with every summary; the keyboard that stood on a lane or a fold stays on the one that took its place.
  // A summary that says what the lanes on screen say leaves them as they are: the numbers are read
  // with every move between lists, and a lane's button is not taken away under the pointer for that.
  drawLanes() {
    const sign = this.summary ? JSON.stringify([this.summary.lanes, this.summary.total]) : null;
    this.lanesTotal.textContent = this.summary ? String(this.summary.total) : '';
    this.drawEntries();
    if (sign !== null && sign === this.lanesSign && this.laneButtons) {
      this.markLanes();
      return;
    }
    this.lanesSign = sign;
    const focus = document.activeElement;
    const within = Boolean(focus) && focus !== this.lanesBox && this.lanesBox.contains(focus);
    const stood = within ? { lane: focus.dataset.lane || null, fold: focus.getAttribute('aria-controls') } : null;
    this.laneButtons = new Map();
    this.foldParts = {};
    const held = document.activeElement === this.lanesBox; // [Try again] handed it the keyboard (handOn)
    if (!this.summary) {
      const retry = this.retryButton(() => {
        this.handOn(retry, this.lanesBox);
        this.summaryError = null;
        this.sync();
      });
      clear(this.lanesBox, this.summaryError ? [errorBox(this.summaryError), retry] : this.loading());
      if (stood) this.lanesBox.focus(); // the lane that had the keyboard is gone: the box keeps it for the lanes that come
      return;
    }
    const { lanes } = this.summary;
    const active = lanes.filter((lane) => lane.remaining > 0 && lane.type !== 'related_to');
    const related = lanes.filter((lane) => lane.remaining > 0 && lane.type === 'related_to');
    const done = lanes.filter((lane) => !(lane.remaining > 0));
    const list = (items) => h('ul', { class: 'rv-lanelist' }, items.map((lane) => h('li', null, this.laneButton(lane))));
    const left = related.reduce((sum, lane) => sum + lane.remaining, 0);
    clear(this.lanesBox,
      active.length ? list(active) : h('p', { class: 'note pad' }, S.review.empty.top),
      related.length ? this.fold('related', S.review.related(related.length, left), S.review.relatedNote, list(related), related) : null,
      done.length ? this.fold('done', S.review.done(done.length), null, list(done), done) : null);
    this.markLanes();
    const stops = this.laneStops();
    const again = stood ? stops.find((button) => (stood.lane ? button.dataset.lane === stood.lane : button.getAttribute('aria-controls') === stood.fold)) : null;
    if (again) this.laneStop(again);
    const stop = held || stood ? again || stops.find((button) => button.getAttribute('tabindex') === '0') : null;
    if (stop) stop.focus(); // the lanes are here: the arrow keys work from a lane, not from the box
    else if (stood) this.lanesBox.focus(); // no lane is left to stand on
  }

  laneButton(lane) {
    const percent = Math.round((lane.progress || 0) * 100);
    const button = h('button', { type: 'button', class: `rv-lane${lane.remaining > 0 ? '' : ' done'}`, tabindex: '-1', 'aria-current': 'false',
      dataset: { lane: lane.id }, 'aria-label': S.review.laneLabel(this.layerName(lane.from), this.layerName(lane.to), lane.type, lane.remaining, percent),
      title: S.review.laneTitle(lane.suggested, lane.confirmed, lane.rejected),
      onclick: () => this.pick({ kind: 'lane', pair: `${lane.from}-${lane.to}`, type: lane.type }) },
    h('span', { class: 'rv-lanename' }, this.laneLabel(lane)),
    h('span', { class: 'rv-laneleft' }, S.review.left(lane.remaining)),
    h('span', { class: 'rv-bar' }, h('i', { style: { width: `${percent}%` } })),
    h('span', { class: 'rv-lanepct' }, `${percent}%`));
    this.laneButtons.set(lane.id, button);
    return button;
  }

  // The count of each list of the entries row: what the queue has left, and what each other list holds.
  drawEntries() {
    const views = this.summary ? this.summary.views : null;
    for (const [name, count] of this.entryCounts) count.textContent = !this.summary ? '' : String(name === 'queue' ? this.summary.total : (views && views[name]) || 0);
  }

  // The list the scope belongs to: the queue for a lane, a pair or a Node, the batches for a card.
  get listName() {
    if (this.scope.kind === 'view') return this.scope.view;
    return this.scope.kind === 'batch' ? 'batched' : 'queue';
  }

  // A folded part of the lanes: it opens by its button, and by itself while it holds the lane shown.
  fold(name, label, note, body, lanes) {
    const id = `rv-fold-${name}`;
    const box = h('div', { id, class: 'rv-foldbody', hidden: !this.folds[name] }, note ? h('p', { class: 'note pad' }, note) : null, body);
    const caret = h('span', { 'aria-hidden': 'true' }, this.folds[name] ? '▾ ' : '▸ ');
    const button = h('button', { type: 'button', class: 'rv-fold', tabindex: '-1', 'aria-expanded': String(Boolean(this.folds[name])), 'aria-controls': id,
      onclick: () => this.setFold(name, box.hidden) }, caret, label);
    this.foldParts[name] = { box, button, caret, ids: lanes.map((lane) => lane.id) };
    return h('div', { class: 'rv-foldbox' }, button, box);
  }

  setFold(name, open) {
    const part = this.foldParts[name];
    this.folds[name] = open;
    if (!part) return;
    part.box.hidden = !open;
    part.button.setAttribute('aria-expanded', String(open));
    part.caret.textContent = open ? '▾ ' : '▸ ';
  }

  // The lane the list is narrowed to, by its id (a bare #review: the first lane), or null.
  currentLane() {
    if (this.scope.kind === 'lane') return `${this.scope.pair}-${this.scope.type}`;
    if (this.scope.kind === 'top' && this.summary) {
      const first = topLane(this.summary.lanes);
      return first ? first.id : null;
    }
    return null;
  }

  // Marks the lane or list that is shown, opens the fold that holds it, and keeps one stop for Tab
  // in the lanes and one in the row of lists.
  markLanes() {
    for (const [name, button] of this.entryButtons) {
      const on = name === this.listName;
      button.setAttribute('aria-current', String(on));
      button.setAttribute('tabindex', on ? '0' : '-1');
    }
    if (!this.laneButtons) return;
    const current = this.currentLane();
    const pair = this.scope.kind === 'pair' ? this.scope.pair : null;
    let stop = null;
    for (const [id, button] of this.laneButtons) {
      const on = id === current;
      button.setAttribute('aria-current', String(on));
      const { from, to } = laneParts(id);
      button.classList.toggle('in-scope', pair === `${from}-${to}`);
      if (on) stop = button;
    }
    for (const [name, part] of Object.entries(this.foldParts)) if (current && part.ids.includes(current) && part.box.hidden) this.setFold(name, true);
    const stops = this.laneStops();
    const kept = stops.find((button) => button.getAttribute('tabindex') === '0');
    this.laneStop(stop || kept || stops[0] || null);
  }

  laneStops() {
    return [...this.lanesBox.querySelectorAll('button')].filter((button) => !button.closest('[hidden]') && !button.classList.contains('retry'));
  }

  laneStop(button) {
    for (const other of this.lanesBox.querySelectorAll('button')) if (!other.classList.contains('retry')) other.setAttribute('tabindex', other === button ? '0' : '-1');
  }

  // ↑/↓, Home and End walk the lanes and the folds; Enter or Space opens the one in focus.
  laneKeys(event) {
    const stops = this.laneStops();
    const index = stops.indexOf(event.target.closest ? event.target.closest('button') : null);
    const move = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: stops.length - 1 }[event.key];
    if (move === undefined || index < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const next = stops[Math.max(0, Math.min(stops.length - 1, move))];
    this.laneStop(next);
    next.focus();
  }

  // --- the list ---------------------------------------------------------------------------------------
  drawListHead() {
    const scope = this.scope;
    const shown = this.page && this.page.key === this.wantedKey() ? this.page.result : null;
    const lane = this.summary ? this.summary.lanes.find((item) => item.id === this.currentLane()) : null;
    let title;
    let extra = null;
    if (scope.kind === 'batch') title = S.review.batch.title; // the head is not shown: the card has its own
    else if (scope.kind === 'view') title = S.review.head[scope.view];
    else if (scope.kind === 'node') {
      title = S.review.head.node(nodeName(shown, scope.node));
      extra = h('button', { type: 'button', class: 'small', onclick: () => this.pick({ kind: 'top' }) }, S.review.wholeQueue);
    } else if (scope.kind === 'reach') {
      title = S.review.head.reach[scope.dir](nodeName(shown, scope.target, this.names), nodeName(shown, scope.node, this.names));
      extra = [...this.reachWays(), h('p', { class: 'note rv-fewer' }, S.review.head.fewer)];
    } else if (scope.kind === 'pair') {
      const [from, to] = scope.pair.split('-');
      title = [layerPill(from), h('span', { class: 'arrow', 'aria-hidden': 'true' }, '→'), layerPill(to), h('span', null, S.review.head.pair)];
    } else if (scope.kind === 'lane') title = this.laneLabel(lane || laneParts(this.currentLane()));
    else title = lane ? this.laneLabel(lane) : S.review.list;
    // The lane's place among the lanes that have rows left: why this lane comes before or after another.
    if (lane && !['pair', 'node', 'reach'].includes(scope.kind)) extra = h('span', { class: 'sub rv-place' }, lane.place ? S.review.head.place(lane.place) : S.review.head.finished);
    const range = shown && shown.items.length ? S.review.range(shown.offset + 1, shown.offset + shown.items.length, shown.total) : '';
    // Why the lane stands where it does, said once for a list of one lane. A list of several lanes
    // says it beside each lane's name (drawList).
    const one = shown && shown.items.length && (shown.lanes || []).length <= 1 ? whyWords(shown.items[0], 'lane') : [];
    // A related_to lane can be deferred as a whole: confirming its Edges changes no impact, so it comes last.
    const whole = lane && (scope.kind === 'lane' || scope.kind === 'top') && lane.type === 'related_to' && lane.remaining > 0;
    const asking = whole && this.laneAsking !== null;
    // The head is drawn anew only when it says something else: its button stays under the pointer otherwise.
    const named = { node: [scope.node], reach: [scope.target, scope.node] }[scope.kind] || [];
    const sign = JSON.stringify([this.route, shown ? [shown.offset, shown.items.length, shown.total, (shown.lanes || []).length] : null,
      lane ? [lane.id, lane.place, lane.remaining] : null, one, Boolean(whole), Boolean(asking), named.map((id) => nodeName(shown, id, this.names))]);
    if (sign === this.headSign) return;
    this.headSign = sign;
    const held = Boolean(this.listHead.querySelector('.rv-deferlane')) && document.activeElement === this.listHead.querySelector('.rv-deferlane');
    clear(this.listHead, h('h3', null, title), h('span', { class: 'sub rv-range', role: 'status' }, range), extra, this.whyLine(one, 'sub rv-lanewhy'),
      whole ? h('button', { type: 'button', class: 'small rv-deferlane', title: S.review.deferLaneTitle, ...(asking ? { 'aria-disabled': 'true', 'aria-busy': 'true' } : {}),
        onclick: () => this.deferLane() }, asking ? S.review.deferringLane : S.review.deferLane(lane.remaining)) : null);
    if (held && adrift()) (this.listHead.querySelector('.rv-deferlane') || this.listBox).focus(); // the head was drawn anew under the keyboard
  }

  // "Why here: ..." for the words of one level (whyWords); nothing when there is no word.
  whyLine(words, cls) {
    return words.length ? h('span', { class: `rv-why ${cls}` }, h('span', { class: 'rv-whyhead' }, S.review.whyFirst), ' ', words.join(' · ')) : null;
  }

  // Whether the keyboard stands on a row of the list (asked before the rows are taken away: a control
  // that is removed loses the keyboard to the page body at once).
  amongRows() {
    const held = document.activeElement;
    return Boolean(held) && held !== this.listBox && this.listBox.contains(held);
  }

  emptyText() {
    if (this.scope.kind === 'view') return S.review.empty[this.scope.view];
    if (this.scope.kind === 'reach') return S.review.empty.reach;
    return this.scope.kind === 'node' ? S.review.empty.node : S.review.empty.queue;
  }

  // The names of Nodes that an opener of an address knows ([[id, 'KEY title'], ...]: the review entry of a
  // break names its target and its Node): the head of a way names a Node by them where no row on screen has
  // it at an end. An address opened by itself (typed, reloaded) has none, and the head names the IDs then.
  knowNames(pairs) {
    for (const pair of Array.isArray(pairs) ? pairs : []) {
      const [id, name] = Array.isArray(pair) ? pair : [];
      if (typeof id !== 'string' || typeof name !== 'string' || !name) continue;
      this.names.delete(id);
      this.names.set(id, name);
    }
    while (this.names.size > NAMES_KEPT) this.names.delete(this.names.keys().next().value);
  }

  // The ways back from the review entry of a break: the reach it came from (the Reach lens of the target)
  // and the first lane of the queue.
  reachWays() {
    const { dir, target } = this.scope;
    return [h('button', { type: 'button', class: 'small rv-reachback', title: S.review.reachBackTitle, onclick: () => this.openAddress(focusAddress(target, dir)) },
      S.review.reachBack[dir]),
      h('button', { type: 'button', class: 'small rv-wholequeue', onclick: () => this.pick({ kind: 'top' }) }, S.review.wholeQueue)];
  }

  drawList() {
    const { result } = this.page;
    const before = this.selected;
    const held = this.listBox.contains(document.activeElement); // the list is drawn anew under the keyboard (it was read again)
    const waited = this.rowWaits; // the list kept the keyboard for a row that went (readList)
    // The same list read again (another window's change, the model reloaded) stays where the viewer scrolled it;
    // another list or page starts at its top.
    const scrolled = this.drawnParams === this.page.params ? this.listBox.scrollTop : 0;
    this.drawnParams = this.page.params;
    this.rowWaits = false;
    this.rows = new Map();
    const lanes = result.lanes || [];
    const children = [];
    let lane = null;
    for (const group of hubGroups(result.items)) {
      if (lanes.length > 1 && group.lane !== lane) { // several lanes in one list (a pair, a Node, a whole view): name each
        lane = group.lane;
        const counted = lanes.find((item) => item.id === lane);
        children.push(h('div', { class: 'rv-lanehead' }, this.laneLabel(laneParts(lane)),
          counted ? h('span', { class: 'sub' }, String(counted.rows)) : null, this.whyLine(whyWords(group.rows[0], 'lane'), 'rv-lanewhy')));
      }
      children.push(this.hubGroup(group, result.view));
    }
    // What an empty list says. How defers get recorded is said on a server started with --read-only (`edit`
    // false), not on one that knows no such mode (absent).
    const deferWords = this.edit === true ? S.review.deferredNote : this.edit === false ? S.review.deferredNoteOff : null;
    if (!result.items.length) {
      children.push(h('p', { class: 'empty' }, this.emptyText()),
        deferWords && this.scope.kind === 'view' && this.scope.view === 'deferred' ? h('p', { class: 'note pad' }, deferWords) : null);
    }
    clear(this.listBox, children);
    this.listBox.scrollTop = scrolled;
    for (const drawn of this.rows.values()) drawn.update();
    // The row that was selected stays selected when the new page still holds it; otherwise the first row is.
    // Not while the note field has the keyboard: then no other row is selected in its place (the list was
    // read again after another window's change, or the field kept the keyboard over a change of list), so
    // that nothing typed lands in the note of another decision. The field keeps the keyboard, read-only
    // (drawNote), and a toast says where the note is when its decision is still in the draft and is not
    // on its way (what became of a decision that was sent is said when its request ends). The first row's
    // main button is the list's stop for Tab until a row is selected (select).
    const typing = document.activeElement === this.noteField && !this.rows.has(before);
    this.selected = null;
    const first = this.rows.has(before) ? before : typing ? undefined : this.rows.keys().next().value;
    if (first) this.select(first);
    else {
      this.drawEvidenceEmpty();
      this.drawNote();
      const top = this.rows.values().next().value;
      if (top) top.open.setAttribute('tabindex', '0');
    }
    if (typing && this.draft.has(before) && !this.sending.has(before)) this.toast(S.review.noteRowLeft, 'info');
    if (held && (adrift() || waited)) (first ? this.rows.get(first).open : this.listBox).focus();
  }

  // The Edges of one hub. The head names the hub (the `to` Node of every row under it) once, says what
  // the hub's rows share of "why here", and counts its Edges: those listed under it, and those of the
  // whole list when another page holds the rest.
  hubGroup(group, view) {
    const id = `rv-hub-${this.serial += 1}`;
    const here = group.rows.length;
    const all = group.rows[0].hubRows ?? here;
    const why = whyWords(group.rows[0], 'hub');
    return h('section', { class: 'rv-hub', role: 'group', 'aria-labelledby': id },
      h('h4', { class: 'rv-hubhead', id }, layerPill(group.node.layer), h('span', { class: 'key' }, group.node.key),
        h('span', { class: 'rv-hubtitle' }, group.node.title),
        why.length ? h('span', { class: 'rv-hubwhy', title: S.review.hubWhyTitle }, why.join(' · ')) : null,
        h('span', { class: 'sub' }, all === here ? S.review.hubRows(all) : S.review.hubRowsOf(here, all))),
      h('ul', { class: 'rv-rows' }, group.rows.map((row) => this.drawRow(row, view))));
  }

  // One Edge of the list: its `from` Node, its type, and an arrow to the key of its `to` Node. That Node
  // is the hub in the head above, which has its title; the row's button still names the whole pair for
  // a screen reader, with spaces between the parts. The reverse Edge, when there is one, stands directly
  // under the row.
  drawRow(row, view) {
    const open = h('button', { type: 'button', class: 'rv-open', tabindex: '-1', 'aria-current': 'false', onclick: (event) => {
      // Pressed from the keyboard (Space: a click without a pointer), or where the evidence takes the
      // place of the list, the keyboard goes along to the evidence, as it does with Enter.
      if (event.detail === 0 || this.narrow()) this.enterEvidence(row.id);
      else {
        this.select(row.id, { now: true });
        this.setPane('evidence');
      }
    } },
    nodeEnd(row.from), ' ', h('span', { class: 'rv-type' }, h('code', null, row.type)), ' ', hubEnd(row.to));
    const sendingLine = h('p', { class: 'rv-sending', id: `rv-sending-${this.serial += 1}`, role: 'status', hidden: true });
    const group = this.decideGroup(row, view, { said: sendingLine.id, fallback: () => open });
    const flags = h('span', { class: 'rv-flags' });
    const reverse = row.reverse ? h('div', { class: 'rv-reverse' }) : null;
    // Where the Edge is instead of the queue: the batch that holds it and what that batch decided
    // (the batched list), or when its defer was recorded and with which note (the deferred list).
    const link = view === 'batched' && row.session ? h('button', { type: 'button', class: 'link rv-batchlink', tabindex: '-1', title: S.review.batch.open,
      onclick: (event) => { event.stopPropagation(); this.pick({ kind: 'batch', id: row.session.id }); } }, h('code', null, row.session.id)) : null;
    const place = link ? h('p', { class: 'rv-held' }, stateBadge(row.session.state), ' ',
      S.review.inBatch(S.review.decision[row.session.decision] || row.session.decision), ' ', link)
      : view === 'deferred' && row.defer ? h('p', { class: 'rv-deferred' }, S.review.deferredAt(localTime(row.defer.recordedAt)),
        row.defer.note ? ` · ${S.review.deferredNoteOf(row.defer.note)}` : null) : null;
    const refusedLine = h('p', { class: 'rv-rowblocked', role: 'note', hidden: true });
    // A click anywhere on the row selects it and shows its evidence at once (a click on one of its buttons
    // does that button's work first).
    const el = h('li', { class: 'rv-row', dataset: { edge: row.id }, onclick: () => this.select(row.id, { now: true }) }, open, group.el,
    h('p', { class: 'rv-reason' }, row.reason || S.review.noReason,
      row.reasonTruncated ? h('span', { class: 'rv-cut', title: S.review.reasonCut }, ' …') : null),
    place, refusedLine, sendingLine,
    h('div', { class: 'rv-meta' }, flags, this.whyLine(whyWords(row, 'row', S, { pill: gainShown(row) }), 'rv-rowwhy')),
    reverse);
    const update = () => {
      const entry = this.draft.get(row.id);
      group.update();
      // A decision whose Edge left the list it was made in, or that a batch holds (the tray lists both
      // apart), does not mark the row the Edge has in another list: none of that row's buttons is pressed.
      el.dataset.decision = entry && !['gone', 'held'].includes(this.standing(row.id)) ? entry.decision : '';
      clear(flags, this.flags(row));
      if (reverse) clear(reverse, this.reverseLine(row));
      // While the request that carries this decision is on its way the row says so, and its buttons are off.
      const sending = this.sending.has(row.id);
      el.classList.toggle('sending', sending);
      sendingLine.hidden = !sending;
      sendingLine.textContent = sending ? S.review.sendingRow[this.posting === 'defers' ? 'defers' : 'prepare'] : '';
      // What the server refused this decision with stands on the row, where the decision is made.
      const items = this.blockedOf(row.id);
      const note = this.refused && this.refused.noteOf === row.id && this.draft.has(row.id);
      refusedLine.hidden = !items && !note;
      clear(refusedLine, items ? [h('strong', null, S.review.refused.row), ' ', this.blockedLine(items)] : note ? S.review.noteRefusedRow : null);
    };
    this.rows.set(row.id, { row, el, open, group, extra: link ? [link] : [], update });
    return el;
  }

  // How the drafted decision on an Edge stands: 'held' (a batch other than the one being replaced holds
  // the Edge: the decision is not sent), else what this reading showed of the Edge ('ok', 'changed',
  // 'gone'; undefined while it is not known).
  standing(edgeId) {
    const holder = this.heldBy.get(edgeId);
    if (holder && !(this.replaces && this.replaces.id === holder.id)) return 'held';
    return this.checks.get(edgeId);
  }

  // The same for every Edge, as draftParts() asks it.
  get stands() {
    return { get: (edgeId) => this.standing(edgeId) };
  }

  // Whether the decision on an Edge is one [Prepare again] put back: the batch being replaced holds the Edge.
  restored(edgeId) {
    return Boolean(this.replaces) && this.replaces.edgeIds.includes(edgeId);
  }

  // The reasons the last request was refused for the decision on an Edge, or null: only while that
  // decision is in the draft as it was sent.
  blockedOf(edgeId) {
    const items = this.refused && this.draft.has(edgeId) ? this.refused.blocked.get(edgeId) : null;
    return items && items.length ? items : null;
  }

  blockedLine(items, { tabindex = null } = {}) {
    return items.map((item, at) => [at ? '; ' : '', blockedWords(item, { openBatch: (id) => this.pick({ kind: 'batch', id }), tabindex })]);
  }

  // The decision buttons of one Edge; `update` presses the one the draft holds. Which buttons there are
  // can change while the row stands (a row of the batched list gains them with [Prepare again] and loses
  // them when its batch is no longer replaced): `update` builds them anew then, and the keyboard that
  // stood on one goes to the button of the same decision, else to `fallback()`. While the request that
  // carries the Edge's decision is on its way the buttons say that they are off (aria-disabled, with the
  // line `said` as their description) and a press does nothing; they are not switched off, which would
  // take the keyboard from them. `tab` is the tabindex its buttons have.
  decideGroup(edge, view, { said = null, fallback = () => null } = {}) {
    const el = h('div', { class: 'rv-decide seg', role: 'group', 'aria-label': S.review.decideFor(edgeName(edge)), hidden: true });
    const group = { el, buttons: [], kinds: null, tab: '-1' };
    group.update = () => {
      const wanted = toggles(view, edge.status, { restored: this.restored(edge.id) });
      if (wanted.join() !== group.kinds) {
        const held = el.contains(document.activeElement) ? document.activeElement.dataset.decision : null;
        group.kinds = wanted.join();
        group.buttons = wanted.map((decision) => h('button', { type: 'button', class: `rv-d rv-d-${decision}`, tabindex: group.tab,
          'aria-pressed': 'false', dataset: { decision }, title: S.review.decisionTitle[decision], onclick: () => this.decide(edge, decision) },
        S.review.decision[decision]));
        clear(el, group.buttons);
        el.hidden = !wanted.length;
        const next = held ? group.buttons.find((button) => button.dataset.decision === held) || fallback() : null;
        if (next) next.focus();
      }
      const entry = this.draft.get(edge.id);
      const sending = this.sending.has(edge.id);
      for (const button of group.buttons) {
        button.setAttribute('aria-pressed', String(Boolean(entry) && entry.decision === button.dataset.decision));
        for (const [name, value] of [['aria-disabled', 'true'], ['aria-describedby', said]]) {
          if (sending && value) button.setAttribute(name, value);
          else button.removeAttribute(name);
        }
      }
    };
    return group;
  }

  // "check again" for a drafted Edge that changed since; the alarm of an Edge that Core would refuse
  // to confirm alone, because it closes a dependency cycle with Edges that are confirmed now (the
  // server's `closesCycle`; nothing is switched off, the decision stays the viewer's); then what
  // confirming would do to impact. The impact pill is also the row's own part of "why here": its
  // tooltip says that the number places the row inside its hub.
  flags(edge) {
    const changed = this.draft.has(edge.id) && this.standing(edge.id) === 'changed';
    return [
      this.restored(edge.id) ? h('span', { class: 'badge plain rv-restored', title: S.review.restoredRowTitle }, S.review.restoredRow) : null,
      changed ? h('span', { class: 'badge warn plain rv-check', title: S.review.checkAgainTitle }, S.review.checkAgain) : null,
      edge.closesCycle ? h('span', { class: 'badge err plain rv-closes', title: S.review.closesCycleTitle }, S.review.closesCycle) : null,
      gainShown(edge) ? h('span', { class: 'pill rv-gain', title: S.review.gainTitle }, S.review.gain(edge.gain)) : null,
      edge.fillsEmpty ? h('span', { class: 'pill rv-fills', title: S.review.fillsEmptyTitle }, S.review.fillsEmpty) : null,
    ];
  }

  // The Edge that runs the other way: its type, its status, and the decision the draft holds for it.
  reverseLine(edge) {
    const reverse = edge.reverse;
    const theirs = this.draft.get(reverse.id);
    const others = (edge.reverseOthers || []).length;
    const cycle = draftedPairCycle(edge, this.draft);
    return [
      h('span', { class: 'rv-revhead' }, `⇄ ${S.review.reverse}`), ' ',
      h('span', { class: 'key' }, `${edge.to.key} → ${edge.from.key}`), ' ', h('code', null, reverse.type), ' ',
      h('span', { class: `st st-${reverse.status}` }, reverse.status), ' · ',
      h('span', { class: theirs ? 'rv-revdraft on' : 'rv-revdraft' }, theirs ? S.review.reverseDraft(S.review.decision[theirs.decision]) : S.review.reverseNoDraft),
      others ? h('span', { class: 'note' }, ` · ${S.review.reverseMore(others)}`) : null,
      reverse.cycle ? h('span', { class: cycle ? 'badge err plain rv-cycle' : 'note rv-cycle' }, cycle ? S.review.cycleBoth : ` · ${S.review.cycleNote}`) : null,
    ];
  }

  drawPager() {
    const { total, offset, items } = this.page.result;
    // The button that turned to this page (turn), or one that has the keyboard while its list is read again.
    const held = this.pagerHeld || [this.prevButton, this.nextButton].find((button) => button === document.activeElement) || null;
    this.pagerHeld = null;
    this.pagerList = this.page.list;
    this.pagerMark(false);
    this.pager.hidden = total <= PAGE && offset === 0;
    this.prevButton.disabled = offset <= 0;
    this.nextButton.disabled = offset + items.length >= total;
    this.pageLabel.textContent = S.review.pageOf(Math.floor(offset / PAGE) + 1, Math.max(1, Math.ceil(total / PAGE)));
    // The keyboard stays where it turned the page, so the next page is one more press. A button that
    // is off now (the first or the last page) hands it to its neighbour; when both are off (one page
    // is left and the pager is gone) it goes to the list. Never to the page body, and not away from
    // where the viewer went meanwhile.
    if (!held || !(adrift() || document.activeElement === held)) return;
    const other = held === this.nextButton ? this.prevButton : this.nextButton;
    (!held.disabled ? held : !other.disabled ? other : this.listBox).focus();
  }

  // --- selection, keys --------------------------------------------------------------------------------
  // The selected row is the one whose evidence the right panel shows and whose note the tray edits.
  // `now`: ask for the evidence at once (a click, Enter); otherwise after a short rest of the cursor.
  select(edgeId, { now = false, focus = false } = {}) {
    const drawn = this.rows.get(edgeId);
    if (!drawn) return;
    if (this.selected !== edgeId) {
      const before = this.rows.get(this.selected);
      if (before) this.markRow(before, false);
      else this.rows.values().next().value.open.setAttribute('tabindex', '-1'); // the stop the list had while no row was selected (drawList)
      this.selected = edgeId;
      this.markRow(drawn, true);
      this.drawNote();
      this.wantEvidence(now);
    } else if (now && this.rest !== null) this.wantEvidence(true);
    if (focus) {
      drawn.open.focus();
      if (drawn.el.scrollIntoView) drawn.el.scrollIntoView({ block: 'nearest' });
    }
  }

  // Only the selected row is a stop for Tab: its main button, then its decision buttons.
  markRow(drawn, on) {
    drawn.el.classList.toggle('on', on);
    drawn.open.setAttribute('aria-current', String(on));
    drawn.group.tab = on ? '0' : '-1';
    for (const button of [drawn.open, ...drawn.group.buttons, ...drawn.extra]) button.setAttribute('tabindex', on ? '0' : '-1');
  }

  // ↑/↓, Home and End move the selection; C, R and D decide the selected row; Enter on a row hands
  // the keyboard to its evidence.
  listKeys(event) {
    if (composing(event) || event.altKey || event.ctrlKey || event.metaKey) return;
    const ids = [...this.rows.keys()];
    if (!ids.length) return;
    const index = ids.indexOf(this.selected);
    const move = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: ids.length - 1 }[event.key];
    if (move !== undefined) {
      event.preventDefault();
      this.select(ids[Math.max(0, Math.min(ids.length - 1, move))], { focus: true });
      return;
    }
    const target = event.target;
    if (event.key === 'Enter' && target.closest && target.closest('.rv-open')) {
      event.preventDefault(); // the button's own click would select without moving the focus
      const row = target.closest('.rv-row');
      if (row) this.enterEvidence(row.dataset.edge);
      return;
    }
    this.decideKey(event, this.selected ? this.rows.get(this.selected).row : null);
  }

  // The keys C, R and D under any layout: in Hangul mode they send ㅊ, ㄱ and ㅇ (dom.mjs keyLetter).
  decideKey(event, edge) {
    const decision = KEYS[keyLetter(event)];
    if (!decision || !edge || event.repeat) return;
    if (event.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName)) return;
    event.preventDefault();
    this.decide(edge, decision);
  }

  enterEvidence(edgeId) {
    this.select(edgeId, { now: true });
    this.setPane('evidence');
    this.evidenceBox.focus();
  }

  // Esc in the evidence returns to the row it belongs to; C, R and D decide it from here too.
  evidenceKeys(event) {
    if (composing(event) || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      this.leaveEvidence();
      return;
    }
    this.decideKey(event, this.shown ? this.shown.edge : null);
  }

  leaveEvidence() {
    this.setPane('list');
    const drawn = this.rows.get(this.selected);
    (drawn ? drawn.open : this.listBox).focus();
  }
}

// The methods of the screen's parts, put on its one prototype (a name is never defined twice).
for (const part of [ReviewDecisions, ReviewEvidence, ReviewTray, ReviewSessions, ReviewWrites]) {
  for (const name of Object.getOwnPropertyNames(part.prototype)) {
    if (name === 'constructor') continue;
    if (Object.hasOwn(ReviewScreen.prototype, name)) throw new Error(`ReviewScreen.${name} is defined twice`);
    Object.defineProperty(ReviewScreen.prototype, name, Object.getOwnPropertyDescriptor(part.prototype, name));
  }
}
