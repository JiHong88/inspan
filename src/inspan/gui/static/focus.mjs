// The Connections tab's screen for one Node (Focus): the target in the middle, what it rests on to
// the left, what rests on it and its code to the right (GET /api/focus/node/{id}). A group shows at
// most 6 rows; one group at a time is opened into pages of 50 (GET /api/focus/node/{id}/group).
//
// The screen shows the server's numbers, marks and order and counts nothing itself. Status is told by
// ● / ◌, by the shape of a group's line and by words for assistive technology, never by colour:
// colour is the layer. Code is named by path and unit name only.
//
// Walking: a press on a Node row opens that Node, and the path walked grows by one step that names the
// relation and its direction. The path is kept with each entry of the browser's history (its state),
// so Back and Forward bring the path of that moment back; the address names the Node and its lens
// (#focus/node/<id>, /down, /up). A walk, a press on a step of the path and Alt+← each add one entry:
// none of them goes through the browser's own Back, so one press is one step whatever the history holds.
//
// Lenses: the same Node seen another way. Connections (the three columns), Reach down and Reach up (the
// whole ladder of one direction and its breaks: GET /api/focus/node/{id}/reach?dir=), and Rule scope for
// a Node that declares appliesTo (its own address, #focus/rule/<id>: what Core judges of the files its globs
// match, GET /api/focus/rule/{id}). The lens a Node opens with is the page's (`defaultLens` of wiring.mjs,
// given to the screen): every way in names its entry, never a lens; an address names its lens itself. The
// target card of Connections carries both ladders in short, read after the Node's answer is drawn.
//
// A file (#focus/file/<id>, GET /api/focus/file/{id}) has a screen here too, with no Node as the target:
// its path and units, the Nodes bound to it by layer and the rules of its path, each list opened into
// pages of 50 (GET /api/focus/file/{id}/group). A Node of it opens with the lens of a walk.
//
// Where a Node came from and what wrote it (source-contract.json). The card carries two lines
// read after the Node's answer is drawn (GET /api/focus/node/{id}/source): the input batch that created
// the Node and its documents, and the ChangeSet that last wrote its record with its approval and the
// number of its history (GET /api/find?kind=changes&node=<id>, asked after that answer: its first request
// can take seconds). The Source lens (#focus/node/<id>/source) shows the same answer whole: the sections
// the Node cites, by document. Three more targets have a screen of their own, each list of them opened
// into pages of 50 at its group route: a document of the ledger's index (#focus/doc/<id>), an input batch
// (#focus/batch/<id>) and a ChangeSet (#focus/change/<id>). A Node of a document, a batch or the Source
// lens opens with the Source lens, one of a ChangeSet at Connections (wiring.mjs defaultLens).
//
// What is drawn is bounded whatever the model holds: at most 8 + 12 groups (one static line each), 6
// rows a closed group, one open group of 50 rows under at most 6 folder heads, and the 6 rows of the
// card's two ladders in short: 170 rows, the last groups drawing fewer while a code group is open
// (fitRows). A ladder is 7 steps and at most 10 break rows. The server sets these caps and its answers keep them; the page
// holds them as well whatever an answer carries (LENS_CAPS, SOURCE_CAPS), as it does for the groups and
// the lists, and its ways to the rest (+N, All N) name the answer's totals.
//
// The screen is one class whose methods stand in modules by what they draw: the reach (focus-reach.mjs), the
// Rule scope lens (focus-scope.mjs), the target's source and the Source lens (focus-source.mjs) and the screens
// of the ledger (focus-ledger.mjs); its rules without a screen are in focus-rules.mjs. What is read, the
// addresses, the path walked and every way to another Node stay here.
import { api, latest } from './api.mjs';
import { STATUS_MARK, clear, errorBox, h, layerVar } from './dom.mjs';
import { below } from './groups.mjs';
import { S } from './i18n.mjs';
import { CRUMBS, DIRS, DOC_ID, FOCUS_ROWS, GLOBS, LADDER_ROWS, LENSES, LIFECYCLE_MARK, PAGE, ROWS, TRAIL_MAX, asked, bindingWords, breakWords, closedRows, counts, cutWords,
  fileName, fitRows, focusCutWords, groupName, headed, historyQuery, layerPill, leftOver, newLadder, newSource, pageDrawn, pageRows, sideGroups, statusMark, verdictLine } from './focus-rules.mjs';
import { FocusReach } from './focus-reach.mjs';
import { FocusScope } from './focus-scope.mjs';
import { FocusSource } from './focus-source.mjs';
import { FocusLedger } from './focus-ledger.mjs';

// What the other modules of the page and the tests import from here.
export { BINDINGS, BREAKS_MAX, CODE_ORDER, CRUMBS, DIRS, DOC_ID, FOCUS_ROWS, GLOBS, GROUP_ORDER, ISSUES_MAX, LADDER_ROWS, LENSES, LENS_CAPS, LIFECYCLE_MARK, PAGE, PAGE_FOLDERS,
  ROWS, SCOPE_COUNTS, SCOPE_OPENS, SCREEN_ROWS, SECTION_MARK, SECTION_STATES, SOURCE_CAPS, SOURCE_PARTS, STEPS, STEP_MARKS, TRAIL_MAX, approvalWords, breakWords, closedRows,
  cutWords, fileName, fitRows, focusCutWords, groupName, historyQuery, ladderState, ledgerCutWords, leftOver, lensParts, newLadder, newSource, operationTarget, pageDrawn,
  pageRows, reachEmpty, reachQuery, scopeCounts, sideGroups, verdictLine } from './focus-rules.mjs';

const NODE_ID = /^[A-Za-z0-9_-]{3,80}$/; // the server's ID pattern: no other text is put into a request
export { STATUS_MARK }; // dom.mjs: the one table of the status marks
const NODE_LENSES = [...DIRS, 'source']; // the lenses a Node's address names after its id (#focus/node/<id>/<lens>)
// The targets that are no Node, each with the pattern of its id and its route (source-contract.json).
const OTHER_ID = { file: NODE_ID, doc: DOC_ID, batch: NODE_ID, change: NODE_ID };
const OTHER_ROUTE = { file: '/api/focus/file/', doc: '/api/focus/doc/', batch: '/api/focus/batch/', change: '/api/focus/change/' };
// The list of every target of that kind (find.mjs): every document of the index (`every`: the list's default view holds
// only the documents with an open section), every input batch, every ChangeSet record.
const OTHER_LIST = { doc: { kind: 'documents', every: 'true' }, batch: { kind: 'batches' }, change: { kind: 'changes' } };
const LINE_SHAPES = ['solid', 'dashed', 'dotted']; // the shapes of a group's line: confirmed or exact, approximate, suggested only

// --- addresses --------------------------------------------------------------------------------------
export const isFocusAddress = (hash) => /^#focus(\/|$)/.test(hash);

// The address of a Node with a lens: Connections is the Node's own address, a reach adds its direction,
// the Source lens adds `source`, and the Rule scope is the rule's address (lens-contract.json and
// source-contract.json `values.addresses`).
export function focusAddress(id, lens = 'connections') {
  if (!id) return '#focus';
  if (lens === 'scope') return `#focus/rule/${id}`;
  return NODE_LENSES.includes(lens) ? `#focus/node/${id}/${lens}` : `#focus/node/${id}`;
}

// The address of a target that is no Node: a file (a registered file record, `a_...`), a document of the
// ledger's index (`f_...`), an input batch (`b_...`) or a ChangeSet (`chg_...`).
export const otherAddress = (kind, id) => `#focus/${kind}/${id}`;
export const fileAddress = (id) => otherAddress('file', id);

// The names of the two Nodes of the review entry of a break, by ID: [[id, 'KEY title'], ...] of the target
// and of the break's Node. The Review tab names the Nodes of the way by them where no row of the way has one
// at an end (its address carries the IDs alone).
export const wayNames = (...nodes) => nodes.filter((node) => node && node.id && node.key).map((node) => [node.id, `${node.key} ${node.title || ''}`.trim()]);

// What the parts after #focus name: the tab's start, a Node with its lens (a rule's address is the Node at
// the Rule scope lens), a file, a document, an input batch, a ChangeSet, or something this screen cannot
// show (a kind it does not know, an id that is none, a lens that is none). An id is held to the server's
// pattern of its route before anything is asked: an id that is not one of that kind is the server's to say (404).
export function parseFocusRoute(parts) {
  const given = parts.filter((part, at) => part !== '' || at < parts.length - 1);
  if (!given.length) return { kind: 'start' };
  const id = NODE_ID.test(given[1] || '') ? given[1] : null;
  if (given[0] === 'node' && id) {
    if (given.length === 2) return { kind: 'node', id, lens: 'connections' };
    if (given.length === 3 && NODE_LENSES.includes(given[2])) return { kind: 'node', id, lens: given[2] };
  }
  if (given[0] === 'rule' && id && given.length === 2) return { kind: 'node', id, lens: 'scope' };
  if (Object.hasOwn(OTHER_ID, given[0]) && given.length === 2 && OTHER_ID[given[0]].test(given[1])) return { kind: given[0], id: given[1] };
  return { kind: 'unshowable' };
}

// The page's address and the state of its history entry, as the screen uses them.
export function browserTrail() {
  return {
    read: () => location.hash,
    state: () => history.state,
    push: (hash, state) => history.pushState(state, '', hash),
    replace: (hash, state) => history.replaceState(state, '', hash),
  };
}

// --- the path walked (pure) -------------------------------------------------------------------------
const text = (value) => (typeof value === 'string' ? value : null);
const stepOf = (node, via = null) => ({ id: node.id, key: text(node.key), title: text(node.title), layer: text(node.layer), via });

// How a row is joined to the target: the Edge's type and which way it runs. `down`: the row rests on
// the target; `up`: the target rests on the row; `both`: related_to has no direction.
export function viaOf(side, groupKey, type) {
  return { type, dir: groupKey === 'related_to' ? 'both' : side };
}

// The relation between two steps as the path writes it: the arrow points at the Node that is rested
// on (`W ←depends_on UX-011`: UX-011 depends on W).
export function viaText(via) {
  return via.dir === 'down' ? `←${via.type}` : via.dir === 'up' ? `${via.type}→` : `↔${via.type}`;
}

// A Node opened from anywhere but a row of this screen starts a new path.
export const trailStart = (node) => [stepOf(node)];

// A walk adds one step; past `max` steps the oldest is dropped.
export function trailWalk(trail, node, via, max = TRAIL_MAX) {
  return [...trail, stepOf(node, via)].slice(-max);
}

// Back to the step at `index`: the steps after it go.
export const trailBack = (trail, index) => trail.slice(0, Math.max(0, index) + 1);

export function sameTrail(a, b) {
  return a.length === b.length && a.every((step, at) => step.id === b[at].id
    && (step.via ? Boolean(b[at].via) && step.via.type === b[at].via.type && step.via.dir === b[at].via.dir : !b[at].via));
}

// The path a history entry holds for the Node `id` (its last step), or null when the entry holds none
// or one that is not a path to that Node. What the state holds is copied field by field.
export function trailOfState(state, id) {
  const kept = state && typeof state === 'object' && state.focus && typeof state.focus === 'object' ? state.focus.trail : null;
  if (!Array.isArray(kept) || !kept.length || kept.length > TRAIL_MAX) return null;
  const trail = [];
  for (const step of kept) {
    if (!step || typeof step !== 'object' || typeof step.id !== 'string' || !NODE_ID.test(step.id)) return null;
    const via = step.via && typeof step.via === 'object' ? step.via : null;
    if (via && !(typeof via.type === 'string' && ['up', 'down', 'both'].includes(via.dir))) return null;
    trail.push(stepOf(step, via ? { type: via.type, dir: via.dir } : null));
  }
  return trail[trail.length - 1].id === id ? trail : null;
}

// What the path shows: the last `shown` steps, each with its place in the path, and how many older
// steps are folded (0 when `unfolded` or when they all fit).
export function crumbs(trail, { unfolded = false, shown = CRUMBS } = {}) {
  const folded = unfolded ? 0 : Math.max(0, trail.length - shown);
  return { folded, steps: trail.slice(folded).map((step, at) => ({ step, index: folded + at })) };
}

// Alt+← alone: one step back on the path.
export function isBackKey(event) {
  return event.key === 'ArrowLeft' && Boolean(event.altKey) && !event.ctrlKey && !event.metaKey && !event.shiftKey;
}

const adrift = () => !document.activeElement || document.activeElement === document.body;

export class FocusScreen {
  // root: the element the screen draws in. bar: the element its path is drawn in (the root itself when
  // none is given). request: api(). nav: the address and the history state
  // (browserTrail). isOpen(): whether this screen is the one on screen now. layerNames(): the names of
  // the layers. recent(): the Nodes opened last, as the search box keeps them. onTarget(id): the screen
  // itself moved to another Node, or to none (the page marks its list and shows the details).
  // openSearch(): put the keyboard into the search box.
  // openReview(address, names): the Review tab at that address (`names`: wayNames of the Nodes it names, for
  // the review entry of a break). onFailure(error): a read failed.
  // home(): what the start shows under its search button (find.mjs: the model in numbers), or null.
  // defaultLens({kind, layer, entry}): the lens a Node opens with (wiring.mjs; the one place that decides
  // it). openList(query): the list a number of a ladder, of a rule's scope or of the card's history opens
  // (find.mjs). onSnapshot(hash): the snapshot an answer was made from (the page lights "model changed" when
  // it is not the one it stands on). onTarget(id, {tab, file}): also says, for a Node opened from the screen
  // of a target that is no Node, which details tab to show (Code for a file's Node, with the file to mark
  // there; Source for a Node of a document or an input batch; History for one of a ChangeSet).
  // toast(words): a short message (a command was copied).
  constructor(root, { bar = null, request = api, nav = browserTrail(), isOpen = () => true, layerNames = () => ({}), recent = () => [],
    onTarget = () => {}, openSearch = () => {}, openReview = () => {}, onFailure = () => {}, home = () => null, defaultLens,
    openList = () => {}, onSnapshot = () => {}, toast = () => {} } = {}) {
    Object.assign(this, { root, request, nav, isOpen, layerNames, recent, onTarget, openSearch, openReview, onFailure, startHome: home, defaultLens, openList,
      onSnapshot, toast });
    this.trail = []; // the path walked; its last step is the target
    this.lens = 'connections'; // how the target is seen: 'connections', 'down', 'up', 'scope' or 'source'
    this.unfolded = false; // the older steps of the path are shown
    this.state = 'start'; // 'start' | 'reading' | 'shown' | 'unknown' | 'unshowable' | 'failed' | 'other'
    this.answer = null; // the answer of the target, when it is shown
    this.error = null;
    this.asking = null; // the read of the target that is on its way: an answer of any other read is dropped
    this.stale = false; // the model was read again while another tab was open: the target is read when this one is shown
    this.ladder = null; // {id, down, up} of the target, each {state, answer, error, asking}: asked once its answer is drawn
    this.scope = null; // {id, state, answer, error, asking}: the rule's scope of the target, asked once its answer is drawn at the Rule scope lens
    this.source = null; // newSource(): the source of the target and what wrote it, asked once its answer is drawn
    // {kind, id, state, answer, unavailable, error, asking, stale, open, back}: the target that is no Node (a file,
    // a document, an input batch, a ChangeSet) the screen shows instead of a Node (the trail is empty then)
    this.other = null;
    this.open = null; // {side, key, offset, page, asking, error}: the one group that is opened
    this.want = null; // where the keyboard goes with the next drawing
    this.reopen = null; // {id, side, key, offset, act}: a group to open again once its Node is read again (expand)
    this.first = new Promise((resolve) => { this.firstHere = resolve; }); // settles when the first target has its answer, or none is asked for
    this.live = h('p', { class: 'sr-only fx-live', role: 'status' });
    this.trailBox = h('nav', { class: 'fx-trail', 'aria-label': S.focus.trail });
    this.body = h('div', { class: 'fx-body scroll' });
    if (bar) clear(bar, this.trailBox);
    clear(this.root, bar ? null : this.trailBox, this.live, this.body);
    if (typeof document !== 'undefined') document.addEventListener('keydown', (event) => this.keys(event));
    this.draw();
  }

  // --- what is shown, and its address -----------------------------------------------------------------
  get target() {
    return this.trail.length ? this.trail[this.trail.length - 1].id : null;
  }

  get address() {
    return this.other ? otherAddress(this.other.kind, this.other.id) : focusAddress(this.target, this.lens);
  }

  // What the history entry of this address keeps: the path.
  get entry() {
    return this.target ? { focus: { trail: this.trail } } : null;
  }

  // Writes the address and the path into the history: a new entry, or the entry there is. Nothing is
  // added when the entry there is holds this address and this path already.
  record(mode) {
    if (!mode) return;
    const kept = this.target ? trailOfState(this.nav.state(), this.target) : null;
    if (mode === 'push' && this.nav.read() === this.address && (this.target ? Boolean(kept) && sameTrail(kept, this.trail) : true)) return;
    this.nav[mode](this.address, this.entry);
  }

  // Opens what a #focus address names (the parts after #focus): typed, a link, Back or Forward, the
  // page's first address. The entry's own path comes back with it; an address without one starts a path.
  // The address names the lens: Back and Forward between two lenses of the Node on screen ask nothing.
  openRoute(parts) {
    const route = parseFocusRoute(parts);
    if (route.kind === 'start') return this.leave({ write: null });
    if (route.kind === 'unshowable') return this.miss();
    if (route.kind !== 'node') {
      return this.other && this.other.kind === route.kind && this.other.id === route.id ? this.show() : this.showOther(route.kind, route.id, { write: null });
    }
    const kept = trailOfState(this.nav.state(), route.id);
    if (route.id === this.target && this.state !== 'unshowable') {
      const lens = route.lens !== this.lens;
      if (kept && !sameTrail(kept, this.trail)) { // the same Node, reached another way
        this.trail = kept;
        this.unfolded = false;
        if (!lens) this.drawTrail();
      }
      if (lens) {
        this.lens = route.lens;
        this.draw();
        this.needScope();
      }
      return this.show();
    }
    return this.go(kept || trailStart({ id: route.id }), { write: null, lens: route.lens });
  }

  // The lens a Node opens with when the way it was opened (`entry`) names none: the page's one rule.
  lensOf(node, entry) {
    return this.defaultLens({ kind: 'node', layer: node.layer || null, entry });
  }

  // A Node opened from anywhere but a row of this screen (search, a row of a list, another tab, a link
  // of the details): a new path, with the lens of the way it was opened (`entry`).
  start(node, { write = 'push', entry = 'link' } = {}) {
    this.go(trailStart(node), { write, lens: this.lensOf(node, entry) });
  }

  // A press on a Node row: one step further.
  walk(row, side, groupKey) {
    this.move(trailWalk(this.trail, row, viaOf(side, groupKey, row.type)), 'walk');
  }

  // A press on a step of the path, or Alt+←: back to that step.
  back(index) {
    if (index < 0 || index >= this.trail.length - 1) return false;
    this.move(trailBack(this.trail, index), 'walk');
    return true;
  }

  // The screen moved by itself to the last step of `trail`, opened by `entry`: a new entry, the page is
  // told (`detail`: the details tab and the file to mark, for a Node opened from a file's screen), and the
  // keyboard goes to the new target's heading when it was in the screen (the control that was pressed
  // goes with what it stood in).
  move(trail, entry, detail = undefined) {
    const claims = adrift() || this.has(document.activeElement);
    if (claims) this.want = { act: 'title' };
    this.go(trail, { write: 'push', lens: this.lensOf(trail[trail.length - 1], entry) });
    this.onTarget(this.target, detail);
  }

  // A Node at a lens (the Rule scope is the rule's own address, #focus/rule/<id>): read from the start.
  go(trail, { write = null, lens = 'connections' } = {}) {
    this.dropOther();
    this.trail = trail;
    this.lens = lens;
    this.unfolded = false;
    this.open = null;
    this.record(write);
    this.body.scrollTop = 0;
    this.read();
  }

  // Another lens of the Node on screen: one new history entry with the same path (as a tab's button adds
  // one), so Back returns to the lens before. Nothing is read: the answers of the Node are here, or on
  // their way. The keyboard goes to the heading of what is shown now, as after any move of the screen.
  switchLens(lens) {
    if (!this.target || lens === this.lens || !LENSES.includes(lens)) return;
    if (adrift() || this.has(document.activeElement)) this.want = { act: 'title' };
    this.lens = lens;
    this.record('push');
    this.body.scrollTop = 0;
    this.draw();
    this.say(S.focus.lens.shown(S.focus.lens.name[lens], this.stepName(this.trail[this.trail.length - 1])));
    this.needScope();
  }

  // The tab's start: no target (search and the Nodes opened last).
  leave({ write = 'push', told = false } = {}) {
    const had = this.target !== null || this.other !== null;
    this.dropOther();
    this.trail = [];
    this.lens = 'connections';
    this.open = null;
    this.reopen = null; // a group the model change was to open again is not opened by a later visit
    this.asking = null;
    this.answer = null;
    this.error = null;
    this.state = 'start';
    this.dropLadder();
    latest('focus'); // a read on its way is dropped
    this.record(write);
    this.draw();
    this.say(S.focus.start); // what was said of the target before is not left standing
    this.firstHere();
    if (told && had) this.onTarget(null);
  }

  // An address that names something this screen cannot show.
  miss() {
    this.dropOther();
    this.trail = [];
    this.lens = 'connections';
    this.open = null;
    this.reopen = null; // a group the model change was to open again is not opened by a later visit
    this.asking = null;
    this.answer = null;
    this.state = 'unshowable';
    this.dropLadder();
    latest('focus');
    this.draw();
    this.say(S.focus.unshowable);
    this.firstHere();
  }

  // --- reading ----------------------------------------------------------------------------------------
  // The tab is on screen (again): a target whose read failed, or that the model was read again under
  // while another tab was open, is read now; the start shows the Nodes opened last as they are now, and
  // is asked for Home with that drawing (a Home that went old behind another tab is read then). The
  // start under a Node the model does not have keeps its target and is a start all the same.
  show() {
    if (this.other) {
      if ((this.other.stale || this.other.state === 'failed') && !this.other.asking) this.readOther();
      return;
    }
    if (this.target && (this.stale || this.state === 'failed') && !this.asking) this.read();
    else if (!this.target || this.state === 'unknown') this.draw();
  }

  // The list of the Nodes opened last changed: a screen that shows it draws it again.
  recentChanged() {
    if (!['shown', 'reading', 'failed', 'other'].includes(this.state)) this.draw();
  }

  // The page read the model again ("model changed", a retry after a failure): the target is read
  // again, with its path; the open group is folded. An answer of the reading before is dropped: the new
  // read takes its place, and behind another tab no read is waited for any more.
  reload() {
    this.open = null;
    if (this.other) {
      if (this.isOpen()) return this.readOther();
      Object.assign(this.other, { stale: true, asking: null, open: null, back: null });
      return undefined;
    }
    if (!this.target) return this.draw();
    if (this.isOpen()) return this.read();
    this.stale = true;
    this.asking = null;
    this.dropLadder();
    return undefined;
  }

  async read() {
    const id = this.target;
    const token = { id };
    if (this.reopen && this.reopen.id !== id) this.reopen = null; // a group to open again belongs to its own Node
    this.asking = token;
    this.stale = false;
    this.answer = null; // the numbers of the Node before are not shown under this one
    this.error = null;
    this.state = 'reading';
    this.dropLadder(); // and neither is its reach
    this.draw();
    this.say(S.focus.readingOf(this.stepName(this.trail[this.trail.length - 1])));
    let payload;
    try {
      payload = await this.request(`/api/focus/node/${encodeURIComponent(id)}`, { signal: latest('focus') });
    } catch (error) {
      if (this.asking !== token) return; // the viewer walked on, or the model was read again: a late answer never acts
      this.asking = null;
      if (error.code === 'ABORTED') return;
      this.reopen = null; // the group is not opened later, at an old page, by another read of this Node
      this.state = error.code === 'NOT_FOUND' ? 'unknown' : 'failed';
      this.error = error;
      this.draw();
      this.say(this.state === 'unknown' ? S.focus.unknown : S.focus.failedLead);
      this.firstHere();
      if (this.state === 'failed') this.onFailure(error);
      return;
    }
    if (this.asking !== token) return;
    this.asking = null;
    const again = this.reopen && this.reopen.id === id ? this.reopen : null;
    this.reopen = null;
    this.answer = payload;
    this.state = 'shown';
    const { target, up, down } = payload.result;
    // The step takes the Node's own key, title and layer: an address knew its id alone, a row of a cut answer a shortened title.
    this.trail = [...this.trail.slice(0, -1), stepOf(target, this.trail[this.trail.length - 1].via)];
    if (this.nav.read() === this.address) this.nav.replace(this.address, this.entry);
    this.ladder = newLadder(id); // its parts hold their place on the card while they are read
    this.source = newSource(id); // and so do the source line and the last-ChangeSet line
    this.draw();
    this.say(S.focus.opened(this.stepName(target), sideGroups('up', up).groups.length, sideGroups('down', down).groups.length));
    this.firstHere();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
    if (again) this.reopenGroup(again); // the group whose page came from this model, under its new head
    this.askLadder(); // only now: the Node's answer is drawn, and nothing of its reach goes before it
    this.needScope(); // and the rule's scope, at that lens
    this.askSource(); // and where the Node came from, with what wrote it last
  }

  retry() {
    if (this.has(document.activeElement)) this.want = { act: 'title' }; // [Try again] goes with its error box
    if (this.other) this.readOther();
    else this.read();
  }

  // --- the reach of the target ------------------------------------------------------------------------
  // The ladder of the Node on screen, both directions (GET /api/focus/node/{id}/reach?dir=), asked once
  // the Node's own answer is drawn. A ladder belongs to the target it was asked for: when the screen
  // moves on (another Node, the start, the model read again) it is dropped, and an answer that comes for
  // it later does nothing.
  dropLadder() {
    this.dropScope(); // the rule's scope of the target goes with its reach
    this.dropSource(); // and so does its source
    if (!this.ladder) return;
    this.ladder = null;
    for (const dir of DIRS) latest(`focus-reach-${dir}`); // a read on its way is dropped
  }

  askLadder() {
    const { ladder } = this;
    if (ladder) for (const dir of DIRS) this.readLadder(ladder, dir);
  }

  async readLadder(ladder, dir) {
    const part = ladder[dir];
    const token = {};
    Object.assign(part, { state: 'reading', error: null, asking: token });
    let payload;
    try {
      payload = await this.request(`/api/focus/node/${encodeURIComponent(ladder.id)}/reach`, { params: { dir }, signal: latest(`focus-reach-${dir}`) });
    } catch (error) {
      if (this.ladder !== ladder || part.asking !== token) return; // the viewer moved on: a late answer never acts
      part.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(part, { state: 'failed', error });
      this.draw();
      this.onFailure(error);
      return;
    }
    if (this.ladder !== ladder || part.asking !== token) return;
    Object.assign(part, { state: 'shown', answer: payload.result, asking: null });
    this.draw();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  // [Try again] of a ladder that could not be read: that direction alone, and the keyboard stays there.
  retryLadder(dir) {
    if (!this.ladder || this.state !== 'shown') return;
    if (this.has(document.activeElement)) this.want = { act: 'lhead', at: dir }; // [Try again] goes with its line
    this.readLadder(this.ladder, dir);
    this.draw();
  }

  // Whether the Node declares a rule's scope: a ladder's answer says it (`rule`), and only then the Rule
  // scope lens is offered.
  get isRule() {
    return Boolean(this.ladder) && DIRS.some((dir) => this.ladder[dir].answer && this.ladder[dir].answer.rule === true);
  }

  // --- the rule's scope of the target -------------------------------------------------------------------
  // The Rule scope lens reads GET /api/focus/rule/{id} once the Node's own answer is drawn, and only at that
  // lens: asked when the lens is opened (an address, a lens pressed, Back or Forward) and kept while the
  // screen stays on the Node, as its ladders are. An answer for a target the screen left does nothing.
  needScope() {
    if (this.lens === 'scope' && this.state === 'shown' && this.target && (!this.scope || this.scope.id !== this.target)) this.readScope(asked(this.target));
  }

  dropScope() {
    if (!this.scope) return;
    this.scope = null;
    latest('focus-rule'); // a read on its way is dropped
  }

  async readScope(part) {
    const token = {};
    this.scope = part;
    Object.assign(part, { state: 'reading', error: null, asking: token });
    let payload;
    try {
      payload = await this.request(`/api/focus/rule/${encodeURIComponent(part.id)}`, { signal: latest('focus-rule') });
    } catch (error) {
      if (this.scope !== part || part.asking !== token) return; // the viewer moved on: a late answer never acts
      part.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(part, { state: 'failed', error });
      this.draw();
      this.onFailure(error);
      return;
    }
    if (this.scope !== part || part.asking !== token) return;
    Object.assign(part, { state: 'shown', answer: payload.result, asking: null });
    this.draw();
    if (this.lens === 'scope') this.say(S.focus.rule.opened(this.stepName(this.trail[this.trail.length - 1]), part.answer.coverage.inScope, part.answer.coverage.deviates));
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  // [Try again] of a scope that could not be read: the keyboard stays at the head of the lens.
  retryScope() {
    if (!this.scope || this.state !== 'shown') return;
    if (this.has(document.activeElement)) this.want = { act: 'shead' };
    this.readScope(this.scope);
    this.draw();
  }

  // --- where the target came from and what wrote it -----------------------------------------------------
  // The card's source line and last-ChangeSet line, and the Source lens, are one answer
  // (GET /api/focus/node/{id}/source), asked once the Node's own answer is drawn, at every lens. Then the
  // number of the Node's history (GET /api/find?kind=changes&node=<id>, its total): its first request can take
  // seconds on a large history, so the line says "…" until it comes and the card waits for nothing. Both belong
  // to the target they were asked for: when the screen moves on they are dropped, and an answer that comes
  // for them later does nothing.
  askSource() {
    const { source } = this;
    if (source && this.state === 'shown' && source.id === this.target && source.state === 'reading' && !source.asking) this.readSource(source);
  }

  dropSource() {
    if (!this.source) return;
    this.source = null;
    for (const name of ['focus-source', 'focus-history', 'focus-source-group']) latest(name); // a read on its way is dropped
  }

  async readSource(part) {
    const token = {};
    Object.assign(part, { state: 'reading', error: null, asking: token, open: null });
    let payload;
    try {
      payload = await this.request(`/api/focus/node/${encodeURIComponent(part.id)}/source`, { signal: latest('focus-source') });
    } catch (error) {
      if (this.source !== part || part.asking !== token) return; // the viewer moved on: a late answer never acts
      part.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(part, { state: 'failed', error });
      this.draw();
      this.onFailure(error);
      return;
    }
    if (this.source !== part || part.asking !== token) return;
    Object.assign(part, { state: 'shown', answer: payload.result, asking: null });
    this.draw();
    if (this.lens === 'source') this.say(S.focus.srcLens.opened(this.stepName(this.trail[this.trail.length - 1])));
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
    this.readHistory(part); // only now: the card's lines are drawn, and the history's first count waits behind nothing of them
  }

  async readHistory(part) {
    const { history } = part;
    const token = {};
    Object.assign(history, { state: 'reading', total: null, error: null, asking: token });
    let payload;
    try {
      payload = await this.request('/api/find', { params: { ...historyQuery(part.id), limit: 1 }, signal: latest('focus-history') });
    } catch (error) {
      if (this.source !== part || history.asking !== token) return;
      history.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(history, { state: 'failed', error });
      this.draw();
      this.onFailure(error);
      return;
    }
    if (this.source !== part || history.asking !== token) return;
    const { total } = payload.result;
    Object.assign(history, Number.isInteger(total) ? { state: 'shown', total, asking: null } : { state: 'failed', error: null, asking: null });
    this.draw();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  // [Try again] of a source that could not be read (`act`: the one pressed): the keyboard goes to the head of
  // what it stood in, the Source lens or the card.
  retrySource(act) {
    if (!this.source || this.state !== 'shown') return;
    if (this.has(document.activeElement)) this.want = { act: act === 'slretry' ? 'srchead' : 'title' };
    this.readSource(this.source);
    this.draw();
  }

  // --- a target that is no Node -------------------------------------------------------------------------
  // The screen of one registered file (GET /api/focus/file/{id}), one document of the ledger's index
  // (GET /api/focus/doc/{id}), one input batch (GET /api/focus/batch/{id}) or one ChangeSet
  // (GET /api/focus/change/{id}): no Node is the target, and the path walked is empty. It opens from an
  // address, a row of a list or of another screen, a pick of the search, or a link of the card
  // (`write`: how the address is written).
  showOther(kind, id, { write = null } = {}) {
    this.dropOther();
    this.trail = [];
    this.lens = 'connections';
    this.open = null;
    this.asking = null;
    this.answer = null;
    this.error = null;
    this.state = 'other';
    this.dropLadder();
    this.other = { kind, ...asked(id), unavailable: null, stale: false, open: null, back: null };
    this.record(write);
    this.body.scrollTop = 0;
    this.readOther();
  }

  // A press on a file, a document, an input batch or a ChangeSet on this screen: its screen, as a new entry;
  // the details show nothing then.
  openOther(kind, id) {
    if (adrift() || this.has(document.activeElement)) this.want = { act: 'title' };
    this.showOther(kind, id, { write: 'push' });
    this.onTarget(null);
  }

  dropOther() {
    if (!this.other) return;
    this.other = null;
    for (const name of ['focus', 'focus-file-group', 'focus-file-doc']) latest(name); // a read of it on its way is dropped
  }

  async readOther() {
    const { other } = this;
    const O = S.focus.other;
    const token = {};
    Object.assign(other, { state: 'reading', answer: null, unavailable: null, error: null, asking: token, stale: false, open: null, back: null });
    this.draw();
    this.say(other.kind === 'file' ? S.focus.file.readingOf(other.id) : O.readingOf(O.kind[other.kind], other.id));
    let payload;
    try {
      payload = await this.request(`${OTHER_ROUTE[other.kind]}${encodeURIComponent(other.id)}`, { signal: latest('focus') });
    } catch (error) {
      if (this.other !== other || other.asking !== token) return; // the viewer went elsewhere, or the model was read again
      other.asking = null;
      if (error.code === 'ABORTED') return;
      other.state = { NOT_FOUND: 'unknown', BROKEN_RECORD: other.kind === 'file' ? 'broken' : 'failed' }[error.code] || 'failed';
      other.error = error;
      this.draw();
      this.say(other.kind === 'file' ? { unknown: S.focus.file.unknown, broken: S.focus.file.broken, failed: S.focus.file.failedLead }[other.state] : O[other.kind][other.state === 'unknown' ? 'unknown' : 'failedLead']);
      this.firstHere();
      if (other.state === 'failed') this.onFailure(error);
      return;
    }
    if (this.other !== other || other.asking !== token) return;
    const { result } = payload;
    // Without a readable ledger a screen of the ledger has no answer; the server says why (gui.unavailable).
    Object.assign(other, result === null ? { state: 'unavailable', unavailable: payload.gui.unavailable, asking: null } : { state: 'shown', answer: result, asking: null });
    this.draw();
    this.say(this.otherOpened(other));
    this.firstHere();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
    if (other.kind === 'file' && other.state === 'shown') this.readBack(other); // only now: the file's own answer is drawn
  }

  // What the screen says when the answer of a target that is no Node is drawn.
  otherOpened(other) {
    const O = S.focus.other;
    if (other.state === 'unavailable') return other.unavailable.state === 'no_ledger' ? O.noLedger : O.unreadable;
    const { answer } = other;
    if (other.kind === 'file') return S.focus.file.opened(answer.target.path, answer.groups.length);
    if (other.kind === 'doc') return O.doc.opened(answer.target.path, answer.target.sections);
    if (other.kind === 'batch') return O.batch.opened(answer.target.id, answer.sections.total);
    return O.change.opened(answer.target.id, answer.operations.total);
  }

  // The way back from a file to the document of the ledger's index at its path (GET /api/focus/file/{id}/doc),
  // asked once the file's answer is drawn. A server without a ledger has none, and the screen says nothing of it.
  async readBack(other) {
    const token = {};
    other.back = { state: 'reading', answer: null, unavailable: null, error: null, asking: token };
    let payload;
    try {
      payload = await this.request(`/api/focus/file/${encodeURIComponent(other.id)}/doc`, { signal: latest('focus-file-doc') });
    } catch (error) {
      if (this.other !== other || !other.back || other.back.asking !== token) return;
      other.back.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(other.back, { state: 'failed', error });
      this.draw();
      this.onFailure(error);
      return;
    }
    if (this.other !== other || !other.back || other.back.asking !== token) return;
    const { result } = payload;
    Object.assign(other.back, result === null ? { state: 'unavailable', unavailable: payload.gui.unavailable, asking: null } : { state: 'shown', answer: result, asking: null });
    this.draw();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  // [Try again] of the way back that could not be read.
  retryBack() {
    const { other } = this;
    if (!other || other.state !== 'shown' || other.kind !== 'file') return;
    if (this.has(document.activeElement)) this.want = { act: 'fdocretry' };
    this.readBack(other);
    this.draw();
  }

  // --- a list opened into pages of 50 -------------------------------------------------------------------
  // One list of a target that is no Node (`slot`: this.other) or of the Source lens (`slot`: this.source),
  // opened into pages of 50 at its group route (`route`: {path, params} that name the list). One list a slot
  // is open: the one that was open folds, and its rows stay until the page is here. A page that comes for a
  // list the viewer folded, or for a target the screen left, does nothing.
  async expandGroup(slot, key, route, offset = 0) {
    if (!slot || slot.state !== 'shown' || (slot !== this.other && slot !== this.source)) return;
    const same = slot.open && slot.open.key === key;
    const token = { key, offset };
    slot.open = { key, route, offset: same ? slot.open.offset : 0, page: same ? slot.open.page : null, asking: token, error: null };
    this.draw();
    const live = () => (slot === this.other || slot === this.source) && slot.open && slot.open.asking === token;
    let payload;
    try {
      payload = await this.request(route.path, { params: { ...route.params, offset, limit: PAGE }, signal: latest(slot === this.source ? 'focus-source-group' : 'focus-file-group') });
    } catch (error) {
      if (!live()) return;
      slot.open.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(slot.open, { error, failed: offset }); // [Try again] asks for this page, not the one on screen
      if (this.holdsGroup(key)) this.want = { act: 'fretry', at: key };
      this.draw();
      this.onFailure(error);
      return;
    }
    if (!live()) return;
    const first = slot.open.page === null;
    Object.assign(slot.open, { page: payload.result, offset, asking: null, error: null });
    if (first && this.holdsGroup(key)) this.want = { act: 'frows', at: key };
    this.draw();
    this.onSnapshot(payload.gui && payload.gui.snapshotHash);
  }

  foldGroup(slot) {
    if (!slot || !slot.open) return;
    const { key } = slot.open;
    if (this.holdsGroup(key)) this.want = { act: 'fmore', at: key };
    slot.open = null;
    latest(slot === this.source ? 'focus-source-group' : 'focus-file-group');
    this.draw();
  }

  turnGroup(slot, delta) {
    const open = slot && slot.open;
    if (!open || !open.page || open.asking) return;
    const next = open.offset + delta * PAGE;
    if (next < 0 || next >= open.page.total) return;
    this.expandGroup(slot, open.key, open.route, next);
  }

  // Whether the keyboard is in the list named `key`, or on what opens it (or nowhere).
  holdsGroup(key) {
    const el = document.activeElement;
    if (adrift()) return true;
    if (!this.has(el)) return false;
    if (el.dataset.act === 'fmore' && el.dataset.at === key) return true; // a count that opens the list (a state of document Focus)
    const box = el.closest ? el.closest('.fx-fgroup') : null;
    return Boolean(box) && box.dataset.key === key;
  }

  // A Node bound to the file, or a rule of its path, pressed on the file's screen: that Node opens with the
  // lens of a walk, as a new path, and the details show its Code tab with this file marked.
  walkFromFile(row) {
    this.move(trailStart(row), 'walk', { tab: 'code', file: this.other && this.other.answer ? this.other.answer.target.path : null });
  }

  // A Node of a document, of an input batch or of a ChangeSet pressed on its screen: that Node opens with the
  // lens of that entry (`doc`, `batch`: Source; `change`: Connections), as a new path, and the details show
  // where it came from (Source), or its history (History) for a Node of a ChangeSet.
  walkFromOther(node, entry) {
    this.move(trailStart(node), entry, { tab: entry === 'change' ? 'history' : 'source' });
  }

  // --- one group opened ---------------------------------------------------------------------------------
  // Opens a group at the page that starts at `offset`; the group that was open folds. The rows on
  // screen stay until the page is here. A page of another model than the Node's answer on screen is not
  // drawn under that answer's head: the Node is read again, and the group opens at that page under its new
  // head (`then`: where the keyboard goes then, when it was not moved meanwhile).
  async expand(side, key, offset = 0, { then = null } = {}) {
    const same = this.open && this.open.side === side && this.open.key === key;
    const token = { side, key, offset };
    this.open = { side, key, offset: same ? this.open.offset : 0, page: same ? this.open.page : null, asking: token, error: null };
    this.draw();
    let payload;
    try {
      payload = await this.request(`/api/focus/node/${encodeURIComponent(this.target)}/group`,
        { params: { side, group: key, offset, limit: PAGE }, signal: latest('focus-group') });
    } catch (error) {
      if (!this.open || this.open.asking !== token) return; // the viewer left this group or this Node
      this.open.asking = null;
      if (error.code === 'ABORTED') return;
      Object.assign(this.open, { error, failed: offset }); // [Try again] asks for this page, not the one on screen
      if (this.holds(side, key)) this.want = { side, key, act: 'retry' };
      this.draw();
      this.onFailure(error);
      return;
    }
    if (!this.open || this.open.asking !== token) return;
    const hash = payload.gui && payload.gui.snapshotHash;
    const head = this.answer && this.answer.gui ? this.answer.gui.snapshotHash : null;
    if (hash && head && hash !== head) { // the model changed since the head was read
      const held = this.holds(side, key) ? this.held() : null;
      this.reopen = { id: this.target, side, key, offset, act: held && held.act };
      this.open = null;
      this.onSnapshot(hash);
      return this.read();
    }
    const first = this.open.page === null;
    const before = this.shownOf(side, key);
    Object.assign(this.open, { page: payload.result, offset, asking: null, error: null });
    if (then && this.untouched()) this.want = then;
    // The keyboard goes on where the rows were cut off, when it was on the control that opened them.
    else if (first && this.holds(side, key)) this.want = { side, key, act: 'row', at: String(Math.min(before, Math.max(0, payload.result.total - offset - 1))), or: 'rows' };
    this.draw();
    return undefined;
  }

  // The group whose page came from a newer model, opened again under the head read from that model: at the
  // same page, or its last one when the group has fewer rows now. A group the new answer has no more stays shut.
  reopenGroup({ side, key, offset, act }) {
    const group = this.answer.result[side].find((entry) => entry.key === key);
    if (!group) return;
    const last = Math.max(0, Math.ceil(group.total / PAGE) - 1) * PAGE;
    const then = act && this.untouched() ? { side, key, act, or: 'close' } : null;
    this.expand(side, key, Math.min(offset, last), { then });
  }

  // Whether the keyboard is nowhere, or on the Node's title, where a drawing that lost its place left it.
  untouched() {
    return adrift() || (this.has(document.activeElement) && document.activeElement.dataset.act === 'title');
  }

  fold() {
    if (!this.open) return;
    const { side, key } = this.open;
    if (this.holds(side, key)) this.want = { side, key, act: 'more', or: 'name' };
    this.open = null;
    latest('focus-group');
    this.draw();
  }

  turn(delta) {
    const { open } = this;
    if (!open || !open.page || open.asking) return;
    const next = open.offset + delta * PAGE;
    if (next < 0 || next >= open.page.total) return;
    this.expand(open.side, open.key, next);
  }

  // Whether the keyboard is inside the group (or nowhere, which is where a browser leaves it when the
  // control it was on goes).
  holds(side, key) {
    const el = document.activeElement;
    if (adrift()) return true;
    const group = el.closest ? el.closest('.fx-group') : null;
    return Boolean(group) && this.has(el) && group.dataset.side === side && group.dataset.key === key;
  }

  // The rows the closed group of that side and key shows.
  shownOf(side, key) {
    const group = this.answer ? this.answer.result[side].find((entry) => entry.key === key) : null;
    return group ? closedRows(group).rows.length : 0;
  }

  // --- keys ---------------------------------------------------------------------------------------------
  // Alt+← goes back one step of the path, while this screen is the one on screen, the path has a step
  // to go back to and the keyboard is not in a text field (there the key belongs to the field or to
  // the browser). The press is taken from the browser, which would go back in its history as well; a
  // key that is held goes one step.
  keys(event) {
    if (event.defaultPrevented || !isBackKey(event) || !this.isOpen() || this.trail.length < 2) return false;
    const el = event.target;
    if (el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return false;
    event.preventDefault();
    if (!event.repeat) this.back(this.trail.length - 2);
    return true;
  }

  // --- drawing ------------------------------------------------------------------------------------------
  // Whether an element is a part of this screen (its path can stand in a bar outside the root).
  has(el) {
    return Boolean(el) && (this.root.contains(el) || this.trailBox.contains(el));
  }

  say(words) {
    this.live.textContent = words;
  }

  stepName(step) {
    return [step.key, step.title].filter(Boolean).join(' ') || step.id;
  }

  // The control that has the keyboard, by name, so that it is found again in what is drawn anew.
  held() {
    const el = document.activeElement;
    if (!el || el === document.body || !this.has(el)) return null;
    const group = el.closest('.fx-group');
    return { act: el.dataset.act || null, at: el.dataset.at || null, side: group ? group.dataset.side : null, key: group ? group.dataset.key : null };
  }

  find({ act, at = null, side = null, key = null }) {
    const within = side ? [[...this.body.querySelectorAll('.fx-group')].find((group) => group.dataset.side === side && group.dataset.key === key)] : [this.trailBox, this.body];
    if (!within[0] || !act) return null;
    return within.flatMap((part) => [...part.querySelectorAll(`[data-act=${act}]`)]).find((el) => at === null || el.dataset.at === at) || null;
  }

  draw() {
    const held = this.held();
    const want = this.want;
    this.want = null;
    this.drawTrail();
    clear(this.body, this.other ? this.otherScreen() : this.state === 'shown' || this.state === 'reading' ? this.lensed() : this.state === 'failed' ? this.failed() : this.starting());
    this.body.setAttribute('aria-busy', String(this.other ? this.other.state === 'reading' : this.state === 'reading'));
    const asked = want || held;
    if (!asked || (!want && !adrift())) return; // the keyboard is elsewhere, or still where it was
    const next = this.find(asked) || (asked.or ? this.find({ ...asked, act: asked.or, at: null }) : null)
      || (asked.side ? this.find({ side: asked.side, key: asked.key, act: 'name' }) : null) || this.find({ act: 'title' });
    if (next) next.focus();
  }

  // The path walked: the tab's start, the folded older steps, and the last steps with the relation that
  // led to each.
  drawTrail() {
    const held = this.held();
    const { folded, steps } = crumbs(this.trail, { unfolded: this.unfolded });
    const items = [h('li', null, this.target || this.other || this.state === 'unshowable'
      ? h('button', { type: 'button', class: 'link fx-home', title: S.focus.homeTitle, 'data-act': 'home', onclick: () => this.home() }, S.focus.home)
      : h('span', { class: 'fx-home', 'aria-current': 'location' }, S.focus.home))];
    if (this.other) { // a target that is no Node is no step of a path: it stands alone after the start
      const { kind, answer } = this.other;
      const path = answer && (kind === 'file' || kind === 'doc') ? answer.target.path : null;
      items.push(h('li', { 'aria-current': 'location' }, h('span', { class: 'sr-only' }, `${this.kindWord(kind)} `),
        h('b', { class: 'fx-step here', title: path }, path ? fileName(path) : this.other.id)));
    }
    if (folded) {
      items.push(h('li', null, h('button', { type: 'button', class: 'small fx-fold', title: S.focus.foldedTitle(folded), 'aria-expanded': 'false', 'data-act': 'fold',
        onclick: () => this.unfold() }, S.focus.folded(folded))));
    } else if (this.trail.length && this.trail[0].via) {
      items.push(h('li', { class: 'fx-cutoff', title: S.focus.trailCut }, h('span', { 'aria-hidden': 'true' }, '…'), h('span', { class: 'sr-only' }, S.focus.trailCut)));
    }
    for (const { step, index } of steps) {
      const last = index === this.trail.length - 1;
      const via = step.via && index > 0 ? [h('span', { class: 'fx-via', 'aria-hidden': 'true' }, viaText(step.via)),
        h('span', { class: 'sr-only' }, ` ${S.focus.via[step.via.dir](step.via.type)}: `)] : null;
      const name = step.key || step.id;
      items.push(h('li', last ? { 'aria-current': 'location' } : null, via, last
        ? h('b', { class: 'fx-step here', title: step.title || null }, name)
        : h('button', { type: 'button', class: 'link fx-step', title: [step.title, S.focus.backTo(name)].filter(Boolean).join(' · '), 'data-act': 'step', 'data-at': String(index),
          onclick: () => this.back(index) }, name)));
    }
    clear(this.trailBox, h('ol', { class: 'fx-crumbs' }, items),
      this.trail.length > 1 ? h('span', { class: 'fx-backkey note' }, S.focus.backKey) : null);
    if (held && held.act && adrift()) { // the path was drawn anew under the keyboard
      const next = this.find(held) || this.find({ act: 'title' });
      if (next) next.focus();
    }
  }

  unfold() {
    this.unfolded = true;
    this.want = { act: 'step', at: '0', or: 'title' };
    this.drawTrail();
    const next = this.find(this.want) || this.find({ act: 'title' });
    this.want = null;
    if (next) next.focus();
  }

  home() {
    this.want = { act: 'title' };
    this.leave({ write: 'push', told: true });
  }

  // No target: what the screen says, the way to the search box, the model in numbers and the Nodes opened last.
  starting() {
    const said = this.state === 'unknown' ? [S.focus.unknown, S.focus.unknownLead] : this.state === 'unshowable' ? [S.focus.unshowable, S.focus.unshowableLead]
      : [S.focus.start, S.focus.startLead];
    const recent = this.recent().slice(0, 8);
    return h('section', { class: `fx-start ${this.state}` },
      h('h3', { tabindex: '-1', 'data-act': 'title' }, said[0]),
      this.state === 'unknown' && this.target ? h('p', { class: 'note' }, h('code', null, this.target)) : null,
      h('p', { class: 'fx-lead' }, said[1]),
      h('p', { class: 'fx-search' }, h('button', { type: 'button', class: 'primary', 'data-act': 'search', onclick: () => this.openSearch() }, S.focus.searchButton),
        ' ', h('span', { class: 'note' }, S.focus.searchKey)),
      this.startHome(),
      h('h4', null, S.focus.recent),
      recent.length ? h('ul', { class: 'fx-recent' }, recent.map((node, at) => h('li', null,
        h('button', { type: 'button', class: 'fx-row', 'data-act': 'recent', 'data-at': String(at), onclick: () => this.move(trailStart(node), 'link') },
          h('span', { class: 'dot', style: { background: layerVar(node.layer) }, 'aria-hidden': 'true' }),
          h('code', { class: 'key' }, node.key || node.id), h('span', { class: 'fx-title' }, node.title || ''), node.layer ? h('span', { class: 'fx-type' }, node.layer) : null))))
        : h('p', { class: 'note' }, S.focus.noRecent));
  }

  // The target's card while its answer is on its way: who it is, as far as the row or the address said, and no number.
  reading() {
    const step = this.trail[this.trail.length - 1];
    return h('div', { class: 'fx-cols none' }, h('section', { class: 'fx-target', style: { '--lc': layerVar(step.layer || '') } }, h('div', { class: 'fx-card' },
      h('div', { class: 'meta' }, step.layer ? layerPill(step.layer) : null, h('code', null, step.key || step.id)),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, step.title || step.key || step.id),
      h('p', { class: 'fx-reading note' }, S.focus.reading))));
  }

  failed() {
    return h('section', { class: 'fx-start failed' },
      h('h3', { tabindex: '-1', 'data-act': 'title' }, this.stepName(this.trail[this.trail.length - 1])),
      h('p', { class: 'fx-lead' }, S.focus.failedLead), errorBox(this.error),
      h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => this.retry() }, S.retry));
  }

  // A Node: the lens bar over what its lens shows.
  lensed() {
    return [this.lensBar(), h('div', { id: 'fx-lens-panel', class: 'fx-lens-panel', role: 'tabpanel', 'aria-labelledby': `fx-lens-${this.lens}` },
      this.state === 'reading' ? this.reading() : DIRS.includes(this.lens) ? this.reachShown(this.lens) : this.lens === 'scope' ? this.scopeShown()
        : this.lens === 'source' ? this.sourceShown() : this.shown())];
  }

  // The lenses of the Node: a row of tabs that the keyboard reaches with Tab once (the one shown); ← and
  // →, Home and End move along the row, and Enter or Space opens the lens in focus. Moving does not
  // open: each lens is an address of its own, and the history gets one entry for each lens opened, not
  // for each one passed (the Review tab's row of lists works the same way). Rule scope is offered only
  // for a Node whose ladder says it declares a rule's scope, and always at the rule's own address; Source
  // comes last, for every Node.
  lensBar() {
    const L = S.focus.lens;
    const lenses = LENSES.filter((lens) => lens !== 'scope' || this.isRule || this.lens === 'scope');
    return h('div', { class: 'fx-lenses', role: 'tablist', 'aria-label': L.label }, lenses.map((lens) => {
      const on = lens === this.lens;
      return h('button', { type: 'button', role: 'tab', id: `fx-lens-${lens}`, class: `fx-lens${on ? ' on' : ''}`, 'aria-selected': String(on),
        'aria-controls': on ? 'fx-lens-panel' : null, tabindex: on ? '0' : '-1', title: L.title[lens], 'data-act': 'lens', 'data-at': lens,
        onclick: () => this.switchLens(lens), onkeydown: (event) => this.lensKeys(event) }, L.name[lens]);
    }));
  }

  lensKeys(event) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const stops = [...this.body.querySelectorAll('.fx-lenses [role=tab]')];
    const index = stops.indexOf(event.target);
    const move = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: stops.length - 1 }[event.key];
    if (move === undefined || index < 0) return;
    event.preventDefault();
    const next = stops[Math.max(0, Math.min(stops.length - 1, move))];
    for (const stop of stops) stop.setAttribute('tabindex', stop === next ? '0' : '-1');
    next.focus();
  }

  shown() {
    const { result } = this.answer;
    const sides = { up: sideGroups('up', result.up), down: sideGroups('down', result.down) };
    const notes = [...cutWords(result.cut), sides.up.left + sides.down.left ? S.focus.groupsLeftOut(sides.up.left + sides.down.left) : null].filter(Boolean);
    const none = !sides.up.groups.length && !sides.down.groups.length;
    // While a group is open into a page, the last groups draw fewer rows, so that the card's ladder rows count in 170 (fitRows).
    const open = this.open ? { key: `${this.open.side}/${this.open.key}`, page: this.open.page } : null;
    const fitted = fitRows(['up', 'down'].flatMap((side) => sides[side].groups.map((group) => [`${side}/${group.key}`, closedRows(group).rows.length])),
      open, LADDER_ROWS, pageDrawn);
    return [notes.length ? h('p', { class: 'fx-cut note', role: 'note' }, notes.join(' ')) : null,
      h('div', { class: `fx-cols${none ? ' none' : ''}` }, this.card(result, { ladder: true }),
        none ? h('p', { class: 'fx-none' }, S.focus.noGroups) : [this.column('up', sides.up.groups, fitted), this.column('down', sides.down.groups, fitted)])];
  }

  // The Reach down or Reach up lens: the card beside the whole ladder of that direction.
  reachShown(dir) {
    return h('div', { class: 'fx-cols reach' }, this.card(this.answer.result), this.reachLens(dir));
  }

  // The target card: key, title, layer, status by symbol, and the verdict line as the server gave it; the
  // source line and the last-ChangeSet line at every lens; in the Connections lens both ladders in short under it.
  card(result, { ladder = false } = {}) {
    const { target, verdict, left } = result;
    const line = verdictLine(verdict);
    const gone = leftOver(left);
    return h('section', { class: 'fx-target', style: { '--lc': layerVar(target.layer) }, 'aria-labelledby': 'fx-title' }, h('div', { class: 'fx-card' },
      h('div', { class: 'meta' }, layerPill(target.layer), h('code', null, target.key), h('span', null, target.type),
        h('span', { class: 'fx-life' }, h('span', { 'aria-hidden': 'true' }, `${LIFECYCLE_MARK[target.lifecycle] || '·'} `), S.focus.lifecycle[target.lifecycle] || target.lifecycle),
        target.standing === 'estimate' ? h('span', { class: 'pill estimate', title: S.estimateTitle([]) }, S.estimate) : null),
      h('h3', { id: 'fx-title', tabindex: '-1', 'data-act': 'title' }, target.title),
      h('div', { class: 'fx-verdict', role: 'group', 'aria-label': S.focus.verdict },
        line.counts.map((item) => h('span', { class: 'fx-vrel' }, h('span', { class: 'fx-vname' }, S.focus.relation[item.relation] || item.relation), ' ', counts(item.confirmed, item.suggested)))),
      line.marks.length ? h('p', { class: 'fx-marks' }, line.marks.map((mark) => h('span', { class: 'fx-mark', title: S.focus.markTitle[mark] },
        mark === 'disputed' ? S.focus.disputed(line.disputed) : S.focus.marks[mark]))) : null,
      h('p', { class: 'fx-expect note' }, line.expects.length
        ? [S.focus.expects, ' ', line.expects.map((item) => S.focus.expect[item.name][item.met ? 'met' : 'missing']).join(' · ')] : S.focus.expectNone),
      line.conditioned ? h('p', { class: 'fx-cond note' }, S.focus.conditioned(line.conditioned)) : null,
      gone.length ? h('p', { class: 'fx-left note' }, S.focus.left, ' ', gone.map((item) => S.focus.leftItem[item.name](item.count)).join(' · ')) : null,
      ladder && this.ladder ? this.cardLadder() : null,
      this.cardSource())); // last: when its answer comes nothing above it moves
  }

  // (The rest of a Reach lens is drawn in focus-reach.mjs: every way of this screen to another Node is written in this module.)
  // A break: the Node (it opens as a new path, like a row of a list), why it is one in words, and the
  // review entry when suggested Edges lie on the way to it.
  breakRow(row, at) {
    const R = S.focus.reach;
    const { review } = row.why;
    return h('li', { class: 'fx-brk' },
      h('button', { type: 'button', class: 'fx-row', title: `${row.key} ${row.title}`, 'data-act': 'brk', 'data-at': String(at), onclick: () => this.move(trailStart(row), 'link') },
        statusMark(row.why.basis), layerPill(row.layer), h('code', { class: 'key' }, row.key), h('span', { class: 'fx-title' }, row.title), h('span', { class: 'fx-type' }, row.type)),
      h('p', { class: 'fx-bwhy note' }, breakWords(row.why).join(' · ')),
      review ? h('button', { type: 'button', class: 'small fx-breview', title: R.reviewTitle(review.suggested, row.key), 'data-act': 'breview', 'data-at': String(at),
        onclick: () => this.openReview(review.address, wayNames(this.trail[this.trail.length - 1], row)) }, R.review(review.suggested)) : null);
  }

  // --- a target that is no Node, drawn -------------------------------------------------------------------
  kindWord(kind) {
    return kind === 'file' ? S.focus.file.kind : S.focus.other.kind[kind];
  }

  // The group route of the target that is no Node, with the arguments that name one of its lists.
  otherRoute(params) {
    return { path: `${OTHER_ROUTE[this.other.kind]}${encodeURIComponent(this.other.id)}/group`, params };
  }

  otherScreen() {
    const { other } = this;
    if (other.kind === 'file') return this.fileScreen();
    const O = S.focus.other;
    const K = O[other.kind];
    if (other.state === 'shown') return { doc: () => this.docShown(other.answer), batch: () => this.batchShown(other.answer), change: () => this.changeShown(other.answer) }[other.kind]();
    if (other.state === 'reading') {
      return h('section', { class: 'fx-file reading' }, h('div', { class: 'meta' }, h('span', { class: 'pill' }, O.kind[other.kind]), h('code', null, other.id)),
        h('h3', { id: 'fx-title', tabindex: '-1', 'data-act': 'title' }, other.id), h('p', { class: 'fx-reading note' }, O.reading));
    }
    if (other.state === 'unavailable') return this.unavailable(other.unavailable, O.kind[other.kind], other.id);
    if (other.state === 'unknown') {
      return h('section', { class: 'fx-start unknown' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, K.unknown), h('p', { class: 'note' }, h('code', null, other.id)),
        h('p', { class: 'fx-lead' }, K.unknownLead),
        h('p', { class: 'fx-search' }, h('button', { type: 'button', class: 'primary', 'data-act': 'search', onclick: () => this.openSearch() }, S.focus.searchButton), ' ',
          h('button', { type: 'button', class: 'small', 'data-act': 'olist', onclick: () => this.openList({ ...OTHER_LIST[other.kind] }) }, K.list)));
    }
    return h('section', { class: 'fx-start failed' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, other.id), h('p', { class: 'fx-lead' }, K.failedLead), errorBox(other.error),
      h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => this.retry() }, S.retry));
  }

  // --- a file, drawn ------------------------------------------------------------------------------------
  fileScreen() {
    const F = S.focus.file;
    const file = this.other;
    if (file.state === 'shown') return this.fileShown(file.answer);
    if (file.state === 'reading') {
      return h('section', { class: 'fx-file reading' }, h('div', { class: 'meta' }, h('span', { class: 'pill' }, F.kind), h('code', null, file.id)),
        h('h3', { id: 'fx-title', tabindex: '-1', 'data-act': 'title' }, file.id), h('p', { class: 'fx-reading note' }, F.reading));
    }
    if (file.state === 'unknown') {
      return h('section', { class: 'fx-start unknown' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, F.unknown), h('p', { class: 'note' }, h('code', null, file.id)),
        h('p', { class: 'fx-lead' }, F.unknownLead),
        h('p', { class: 'fx-search' }, h('button', { type: 'button', class: 'primary', 'data-act': 'search', onclick: () => this.openSearch() }, S.focus.searchButton), ' ',
          h('button', { type: 'button', class: 'small', 'data-act': 'asnode', onclick: () => this.move(trailStart({ id: file.id }), 'link') }, F.asNode(file.id))));
    }
    if (file.state === 'broken') {
      return h('section', { class: 'fx-start broken' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, F.broken), h('p', { class: 'note' }, h('code', null, file.id)),
        h('p', { class: 'fx-lead' }, F.brokenLead), h('p', { class: 'note' }, h('code', null, file.error.code), ' ', file.error.message || ''),
        h('p', null, h('button', { type: 'button', class: 'small', 'data-act': 'broken', onclick: () => this.openList({ kind: 'broken' }) }, F.brokenList)));
    }
    return h('section', { class: 'fx-start failed' }, h('h3', { tabindex: '-1', 'data-act': 'title' }, file.id), h('p', { class: 'fx-lead' }, F.failedLead), errorBox(file.error),
      h('button', { type: 'button', class: 'retry', 'data-act': 'retry', onclick: () => this.retry() }, S.retry));
  }

  // A file: its path and state, the document of the ledger's index at its path, the command of its rules, the
  // names of its units, the Nodes bound to it by layer, and the rules of its path with this file's judgement under each.
  fileShown(answer) {
    const F = S.focus.file;
    const { target, units, groups, rules, left } = answer;
    const cut = focusCutWords(answer.cut);
    const names = this.layerNames();
    const route = (group) => this.otherRoute({ group });
    const unitRow = (row) => h('li', { class: 'fx-unitrow' }, h('code', { class: 'fx-unit' }, typeof row === 'string' ? row : row.name)); // a page of the group route: {name}
    return h('section', { class: 'fx-file', 'aria-labelledby': 'fx-title' },
      h('div', { class: 'meta' }, h('span', { class: 'pill' }, F.kind), target.condition ? h('span', { class: 'pill' }, S.focus.group.condition[target.condition] || target.condition) : null),
      h('h3', { id: 'fx-title', class: 'fx-path', tabindex: '-1', 'data-act': 'title', title: target.path }, target.path),
      this.backLine(),
      cut.length ? h('p', { class: 'fx-cut note', role: 'note' }, cut.join(' ')) : null,
      this.pagedGroup(this.other, 'units', { name: F.units, total: units.total, rows: units.rows, most: FOCUS_ROWS, route: route('units'), draw: unitRow, empty: F.noUnits, cls: 'fx-units' }),
      h('section', { class: 'fx-fbound', 'aria-labelledby': 'fx-fbound-head' }, h('h4', { id: 'fx-fbound-head' }, F.bound),
        h('p', { class: 'note' }, groups.length ? F.boundLead : F.noBound),
        left.unreadableNodes > 0 ? h('p', { class: 'note fx-left' }, F.unreadable(left.unreadableNodes)) : null,
        groups.map((group) => this.pagedGroup(this.other, group.key, { name: S.focus.group.layer(group.key, names[group.key] || ''), total: group.total, rows: group.rows, most: ROWS,
          route: route(group.key), layer: group.key, level: 'h5',
          head: [h('span', { class: 'fx-gcount' }, counts(group.confirmed, group.suggested)), h('span', { class: 'sr-only' }, ` ${group.line === 'solid' ? S.focus.group.solid : S.focus.group.dotted}. `),
            h('span', { class: 'fx-gtypes' }, F.bindingsOf(group.total, group.nodes), ' · ', Object.entries(group.relations).map(([relation, n]) => `${S.focus.relation[relation] || relation} ${n}`).join(' · '))],
          line: group.line, draw: (row, at) => this.boundRow(row, at, group.key) }))),
      rules === null ? h('section', { class: 'fx-fgroup fx-frules', 'data-key': 'rules' }, h('header', { class: 'fx-ghead' }, h('h4', null, F.rules)), h('p', { class: 'fx-rempty' }, F.rulesNull),
        h('p', { class: 'note' }, F.rulesNullLead), h('p', null, h('button', { type: 'button', class: 'small', 'data-act': 'broken', onclick: () => this.openList({ kind: 'broken' }) }, F.brokenList)))
        : this.pagedGroup(this.other, 'rules', { name: F.rules, total: rules.total, rows: rules.rows, most: FOCUS_ROWS, route: route('rules'), draw: (row, at) => this.ruleRow(row, at),
          empty: F.noRules, cls: 'fx-frules', lead: [F.rulesLead, ' ', F.summary(rules.summary)], tail: this.command(answer.cli, answer.field, null) }));
  }

  // The way back from a file to the document of the ledger's index at its path (GET /api/focus/file/{id}/doc):
  // nothing while it is read or on a server without a ledger; one line when it cannot be read.
  backLine() {
    const F = S.focus.file;
    const { back } = this.other;
    if (!back || back.state === 'reading' || (back.state === 'unavailable' && back.unavailable.state === 'no_ledger')) return null;
    if (back.state === 'failed') {
      return h('p', { class: 'error fx-fdoc', role: 'alert' }, F.docFailed, ' ', h('button', { type: 'button', class: 'retry small', 'data-act': 'fdocretry', onclick: () => this.retryBack() }, S.retry));
    }
    if (back.state === 'unavailable') return h('p', { class: 'note fx-fdoc' }, F.docUnreadable(back.unavailable.error ? back.unavailable.error.message : ''));
    const doc = back.answer.document;
    if (!doc) return h('p', { class: 'note fx-fdoc' }, F.noDoc);
    return h('p', { class: 'fx-fdoc' }, F.doc, ' ', h('button', { type: 'button', class: 'link fx-path', title: S.focus.other.open(S.focus.other.kind.doc, doc.path), 'data-act': 'fdoc',
      onclick: () => this.openOther('doc', doc.id) }, doc.path));
  }

  // One list of a target that is no Node, or of the Source lens (`slot`: this.other, this.source): its head,
  // its first rows as the answer carries them, at most `most`, and the way to every row (+N ▸, then pages of
  // 50 under a pager, at its group route `route`). Its heading stands at `level` of the outline.
  pagedGroup(slot, key, { name, total, rows: carried, most = ROWS, draw, route, empty = null, cls = '', head = null, lead = null, tail = null, layer = null, line = null, level = 'h4' }) {
    const G = S.focus.group;
    const open = slot.open && slot.open.key === key ? slot.open : null;
    const page = open && open.page ? open.page : null;
    const rows = carried.slice(0, most);
    const list = page ? page.rows.slice(0, PAGE) : rows;
    const count = Math.min(PAGE, list.length);
    const range = page ? { from: count ? page.offset + 1 : 0, to: count ? page.offset + count : 0, total: page.total } : null;
    const cut = slot.answer.cut;
    const more = total - rows.length;
    let foot = null;
    if (!open) {
      const [label, title] = more > 0 ? [G.more(more), G.moreTitle(more)] : cut && rows.length ? [G.whole, G.wholeTitle] : [null, null];
      foot = label ? h('footer', { class: 'fx-gfoot' }, h('button', { type: 'button', class: 'small fx-more', title, 'aria-expanded': 'false', 'data-act': 'fmore', 'data-at': key,
        onclick: () => this.expandGroup(slot, key, route, 0) }, label)) : null;
    } else {
      const waiting = Boolean(open.asking);
      const close = h('button', { type: 'button', class: 'small ghost fx-close', title: G.closeTitle, 'data-act': 'fclose', 'data-at': key, onclick: () => this.foldGroup(slot) }, G.close);
      const turn = (act, delta, label, off) => h('button', { type: 'button', class: 'small', 'data-act': act, 'data-at': key, 'aria-disabled': String(off || waiting),
        'aria-busy': waiting ? 'true' : null, onclick: () => { if (!off) this.turnGroup(slot, delta); } }, label);
      if (open.error) {
        foot = h('footer', { class: 'fx-gfoot' }, errorBox(open.error), h('button', { type: 'button', class: 'retry small', 'data-act': 'fretry', 'data-at': key,
          onclick: () => this.expandGroup(slot, key, route, open.failed) }, S.retry), close);
      } else if (!page) {
        foot = h('footer', { class: 'fx-gfoot' }, h('button', { type: 'button', class: 'small fx-more', 'aria-expanded': 'true', 'aria-disabled': 'true', 'aria-busy': 'true',
          'data-act': 'fmore', 'data-at': key }, S.focus.reading), close);
      } else {
        foot = h('footer', { class: 'fx-gfoot fx-pager' }, turn('fprev', -1, G.prev, open.offset <= 0),
          h('span', { class: 'sub', role: 'status' }, range.to ? G.range(range.from, range.to, range.total) : G.none(range.total)),
          turn('fnext', 1, G.next, open.offset + PAGE >= page.total), close);
      }
    }
    return h('section', { class: `fx-fgroup ${cls}${open ? ' open' : ''}`.trim(), 'data-key': key, style: layer ? { '--lc': layerVar(layer) } : null },
      line ? h('span', { class: `fx-line ${LINE_SHAPES.includes(line) ? line : 'dotted'}`, 'aria-hidden': 'true' }) : null,
      h('header', { class: 'fx-ghead' }, layer ? layerPill(layer) : null, h(level, { tabindex: '-1', 'data-act': 'fname', 'data-at': key }, name, layer ? null : ` ${total}`), head),
      lead ? h('p', { class: 'note' }, lead) : null, tail,
      list.length ? h('ul', { class: 'fx-rows', tabindex: page ? '-1' : null, 'data-act': page ? 'frows' : null, 'data-at': page ? key : null,
        'aria-label': range ? G.rows(name, range.from, range.to, range.total) : name, 'aria-busy': open && open.asking ? 'true' : null }, list.map((row, at) => draw(row, at)))
        : empty && !total ? h('p', { class: 'note' }, empty) : null,
      page && page.cut ? h('p', { class: 'fx-cut note', role: 'note' }, S.focus.file.pageCut(page.cut.chars, Object.hasOwn(page.cut, 'bindings') ? page.cut.bindings : 0)) : null, // a page cut to fit (contract 6)
      foot);
  }

  // A binding of the file to a Node: status by symbol, the Node, the relation, the unit it names and the
  // part of the Node it points at. A press opens the Node.
  boundRow(row, at, key) {
    const G = S.focus.group;
    return h('li', null, h('button', { type: 'button', class: 'fx-row', title: `${row.key} ${row.title}`, 'data-act': 'frow', 'data-at': `${key}/${at}`, onclick: () => this.walkFromFile(row) },
      statusMark(row.status), h('code', { class: 'key' }, row.key), h('span', { class: 'fx-title' }, row.title), h('span', { class: 'fx-type' }, S.focus.relation[row.relation] || row.relation),
      row.unit !== null ? h('code', { class: 'fx-unit' }, row.unit) : null,
      row.nodePath ? [h('span', { class: 'sr-only' }, ` ${G.nodePath} `), h('code', { class: 'fx-nodepath', title: G.nodePathTitle }, row.nodePath)] : null));
  }

  // A rule of the file's path: the rule (a press opens it), this file's judgement, the globs that put the
  // file in its scope (or that it is bound outside it), and the file's bindings to it.
  ruleRow(row, at) {
    const F = S.focus.file;
    const named = row.scope ? row.scope.matched.slice(0, GLOBS) : [];
    return h('li', { class: 'fx-frule' },
      h('button', { type: 'button', class: 'fx-row', title: `${row.key} ${row.title}`, 'data-act': 'frow', 'data-at': `rules/${at}`, onclick: () => this.walkFromFile(row) },
        layerPill(row.layer), h('code', { class: 'key' }, row.key), h('span', { class: 'fx-title' }, row.title), h('span', { class: 'fx-type' }, S.find.list.judgement[row.judgement] || row.judgement)),
      h('p', { class: 'fx-bwhy note' }, row.scope ? [F.inScope, ' ', named.map((pattern, i) => [i ? ', ' : null, h('code', null, pattern)]),
        row.scope.matchedTotal > named.length ? ` ${S.find.list.whyMore.more(row.scope.matchedTotal - named.length)}` : null] : F.outside,
      row.bindingTotal ? [' · ', bindingWords(row.bindings, row.bindingTotal)] : null));
  }

  column(side, groups, fitted) {
    return h('section', { class: `fx-col ${side}`, 'aria-labelledby': `fx-${side}` }, h('h4', { id: `fx-${side}` }, S.focus[side]),
      groups.length ? groups.map((group) => this.group(side, group, fitted.get(`${side}/${group.key}`))) : h('p', { class: 'fx-empty note' }, side === 'up' ? S.focus.noUp : S.focus.noDown));
  }

  // One neighbour group: the head (layer colour, counts by Edge type, ● / ◌ counts, the review entry),
  // one static line whose shape says whether a connection is confirmed, its rows (closed, `most` at most), and what opens it.
  group(side, group, most = ROWS) {
    const open = this.open && this.open.side === side && this.open.key === group.key ? this.open : null;
    const name = groupName(group, this.layerNames());
    const nodes = group.kind === 'nodes';
    const solid = group.line === 'solid';
    const page = open && open.page ? pageRows(open.page) : null;
    const closed = closedRows(group, most);
    const list = page ? (nodes ? page.rows.map((row, at) => this.nodeRow(side, group.key, row, at)) : this.fileRows(page.files))
      : closed.rows.map((row, at) => (nodes ? this.nodeRow(side, group.key, row, at) : this.folderRow(row)));
    const range = page ? this.range(open.page) : null;
    return h('section', { class: `fx-group${open ? ' open' : ''}${nodes ? '' : ' code'}`, 'data-side': side, 'data-key': group.key,
      style: nodes && group.key !== 'related_to' ? { '--lc': layerVar(group.key) } : null },
    h('span', { class: `fx-line ${solid ? 'solid' : 'dotted'}${group.key === 'related_to' ? ' plain' : ''}`, 'aria-hidden': 'true' }),
    h('header', { class: 'fx-ghead' },
      h('h5', { tabindex: '-1', 'data-act': 'name' }, name), h('span', { class: 'fx-gcount' }, counts(group.confirmed, group.suggested)),
      h('span', { class: 'sr-only' }, ` ${solid ? S.focus.group.solid : S.focus.group.dotted}. `),
      nodes ? h('span', { class: 'fx-gtypes' }, Object.entries(group.types).map(([type, count]) => `${type} ${count}`).join(' · '))
        : h('span', { class: 'fx-gtypes' }, S.focus.group.files(group.files)),
      nodes && group.review > 0 ? h('button', { type: 'button', class: 'small fx-review', title: S.focus.group.reviewTitle, 'aria-label': S.focus.group.reviewTitle,
        'data-act': 'review', onclick: () => this.openReview(this.answer.result.review.address) }, S.focus.group.review) : null),
    list.length ? h('ul', { class: 'fx-rows', tabindex: page ? '-1' : null, 'data-act': page ? 'rows' : null,
      'aria-label': range ? S.focus.group.rows(name, range.from, range.to, range.total) : name, 'aria-busy': open && open.asking ? 'true' : null }, list) : null,
    open && open.page && open.page.cut ? h('p', { class: 'fx-cut note', role: 'note' }, S.focus.file.pageCut(open.page.cut.chars, 0)) : null, // a page cut to fit
    this.foot(side, group, open, closed.more, range));
  }

  range(page) {
    const count = Math.min(PAGE, page.kind === 'files' ? page.files.length : page.rows.length);
    // A page that came back with no row is no range of rows: the foot then says that no row is here.
    return { from: count ? page.offset + 1 : 0, to: count ? page.offset + count : 0, total: page.total };
  }

  // Under the rows: what opens the group (+N ▸), or, for the open group, its pager and what folds it.
  foot(side, group, open, more, range) {
    const G = S.focus.group;
    const cut = this.answer.result.cut;
    if (!open) {
      const [label, title] = group.kind === 'files' ? [G.fileRows(group.total), G.fileRowsTitle]
        : more ? [G.more(more), G.moreTitle(more)] : cut && cut.chars !== null ? [G.whole, G.wholeTitle] : [null, null];
      return label ? h('footer', { class: 'fx-gfoot' }, h('button', { type: 'button', class: 'small fx-more', title, 'aria-expanded': 'false', 'data-act': 'more',
        onclick: () => this.expand(side, group.key, 0) }, label)) : null;
    }
    const waiting = Boolean(open.asking);
    const close = h('button', { type: 'button', class: 'small ghost fx-close', title: G.closeTitle, 'data-act': 'close', onclick: () => this.fold() }, G.close);
    if (open.error) {
      return h('footer', { class: 'fx-gfoot' }, errorBox(open.error),
        h('button', { type: 'button', class: 'retry small', 'data-act': 'retry', onclick: () => this.expand(side, group.key, open.failed) }, S.retry), close);
    }
    if (!open.page) { // the first page is on its way: the control that asked stays where the keyboard is
      return h('footer', { class: 'fx-gfoot' }, h('button', { type: 'button', class: 'small fx-more', 'aria-expanded': 'true', 'aria-disabled': 'true', 'aria-busy': 'true', 'data-act': 'more' },
        S.focus.reading), close);
    }
    // A pager button that cannot be pressed says so by aria-disabled: a button that is switched off loses the keyboard.
    const turnButton = (act, delta, label, off) => h('button', { type: 'button', class: 'small', 'data-act': act, 'aria-disabled': String(off || waiting),
      'aria-busy': waiting ? 'true' : null, onclick: () => { if (!off) this.turn(delta); } }, label);
    return h('footer', { class: 'fx-gfoot fx-pager' },
      turnButton('prev', -1, G.prev, open.offset <= 0),
      h('span', { class: 'sub', role: 'status' }, range.to ? G.range(range.from, range.to, range.total) : G.none(range.total)),
      turnButton('next', 1, G.next, open.offset + PAGE >= open.page.total), close);
  }

  // A Node row: status by symbol (and by a word for a screen reader), key, title, the Edge's type. A
  // press walks to that Node.
  nodeRow(side, groupKey, row, at) {
    return h('li', null, h('button', { type: 'button', class: 'fx-row', title: `${row.key} ${row.title}`, 'data-act': 'row', 'data-at': String(at),
      onclick: () => this.walk(row, side, groupKey) },
    statusMark(row.status), groupKey === 'related_to' ? layerPill(row.layer) : null,
    h('code', { class: 'key' }, row.key), h('span', { class: 'fx-title' }, row.title), h('span', { class: 'fx-type' }, row.type)));
  }

  folderPath(path, rest) {
    return rest ? S.focus.group.restOf(path) : path || S.focus.group.appFolder;
  }

  // A folder row of a closed code group, as the server made it: the folder (or the one file), its files, ● / ◌.
  folderRow(row) {
    return h('li', { class: 'fx-row fx-folder' }, h('span', { class: 'fx-path', title: row.path || null }, this.folderPath(row.path, row.rest)),
      row.files > 1 ? h('span', { class: 'fx-type' }, S.focus.group.files(row.files)) : null, h('span', { class: 'fx-fcount' }, counts(row.confirmed, row.suggested)));
  }

  // The file rows of one page, under the folders groups.mjs makes of them. A row is one binding: its
  // status, the file's path below its folder, the unit's name when the binding names one, the
  // file's own state when it is dead or stale, and on a line of its own the part of the Node the
  // binding points at when it names one (`nodePath`, a JSON pointer, as the text the server sent: a long
  // one comes cut at its start). Two bindings of one file and one unit differ in that part alone; a
  // binding of the whole Node shows nothing more. Never a line number or a content. A folder head is a
  // name only: the rows under it are the ones of this page, and a count of them would read as the folder's.
  fileRows(groups) {
    const G = S.focus.group;
    return groups.flatMap((group) => {
      const head = headed(group) ? h('li', { class: 'fx-row fx-folder fx-fhead' }, h('span', { class: 'fx-path' }, this.folderPath(group.path, group.rest))) : null;
      return [head, ...group.rows.map((row) => h('li', { class: `fx-row fx-file${head ? ' in' : ''}`, title: row.path },
        statusMark(row.status), h('span', { class: 'fx-path' }, head ? below(row.path, group.path) : row.path),
        row.unit !== null ? h('code', { class: 'fx-unit' }, row.unit) : null,
        row.condition ? h('span', { class: 'pill' }, G.condition[row.condition] || row.condition) : null,
        row.nodePath ? [h('span', { class: 'sr-only' }, ` ${G.nodePath} `), h('code', { class: 'fx-nodepath', title: G.nodePathTitle }, row.nodePath)] : null))];
    }).filter(Boolean);
  }
}

// The methods of the screen's parts, put on its one prototype (a name is never defined twice).
for (const part of [FocusReach, FocusScope, FocusSource, FocusLedger]) {
  for (const name of Object.getOwnPropertyNames(part.prototype)) {
    if (name === 'constructor') continue;
    if (Object.hasOwn(FocusScreen.prototype, name)) throw new Error(`FocusScreen.${name} is defined twice`);
    Object.defineProperty(FocusScreen.prototype, name, Object.getOwnPropertyDescriptor(part.prototype, name));
  }
}
