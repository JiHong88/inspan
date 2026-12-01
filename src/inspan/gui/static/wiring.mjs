// What the page does between its parts (app.mjs), written as functions that are handed those parts:
// the project facts every tab gets, reading failed panes again when the status is back, telling the
// search box which Nodes were opened, giving the keyboard to what a search pick opened, reading a
// tab's address only while that tab is open, what an address names and where the page lands, where the
// alias addresses lead, and what the tab buttons write into the history. app.mjs
// only gathers the elements and calls these, so each rule can be run without a page.
import { isFindAddress } from './find.mjs';
import { isReviewAddress, parseReviewRoute, reviewRoute } from './review.mjs';
import { openedNode } from './search.mjs';
import { PASSING_CODES, StatusMonitor } from './status.mjs';
import { isStepsAddress, parseStepsRoute, stepsRoute } from './steps.mjs';

// The project as the tabs use it, from GET /api/project. `exportDir` is the absolute folder saved
// documents go to: the Documents tab prints its commands with it (`--out`), so they run from anywhere.
// `edit` is the server's `gui.edit` as it came: absent on a server that prepares no batch at all,
// false on one started with --read-only (the Review tab's tray says which).
export function projectFacts(payload, lang) {
  const { result, gui } = payload;
  return { ...result, layerNames: gui.layerNames[lang] || gui.layerNames.en, cliProject: gui.cliProject,
    exportRelative: gui.exportRelative, exportDir: gui.exportDir, edit: gui.edit };
}

// One automatic retry per action of the viewer. A read that fails again after its retry (a read
// slower than the request limit makes the server busy by itself, so the status "recovers" every
// time it ends) would otherwise be asked for again for as long as the page is open.
// A request failed for a reason that passes by itself (busy, recovery, no connection): the status
// is read now, not at the next poll. The badge shows the trouble at once, and the return to OK that
// follows is seen: that return is what reads the failed panes and the search box again, and an
// outage shorter than the poll's pace would otherwise never show.
export const readsStatus = (code) => PASSING_CODES.has(code);

// A pane that failed shows its own error box and needs no message on top of it. The status is still
// read at once for a failure that passes by itself: the return to OK is what reads the pane again.
export function paneFailed(error, status) {
  if (readsStatus(error.code) && status) status.poll();
}

// The tab of the open view is marked and kept in sight: in a narrow window the tab bar scrolls
// sideways, and the last of six tabs starts outside it.
export function markTab(tab, on) {
  tab.classList.toggle('on', on);
  tab.setAttribute('aria-current', on ? 'page' : 'false');
  if (on) tab.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

export class RetryOnce {
  constructor() {
    this.armed = true;
  }

  // The viewer pressed a key or a button: whatever fails from here on is new.
  acted() {
    this.armed = true;
  }

  take() {
    const armed = this.armed;
    this.armed = false;
    return armed;
  }
}

// What to read again now that the status is OK after busy, recovery or no connection:
// 'restart' (the first load failed: start over), 'detail' (only the details failed: the first tab
// keeps what its centre shows), 'all' (the view on screen), or null (nothing failed for a passing
// reason, the page is not up yet, or the last automatic retry is what failed).
// `fatalCode` is the first load's error code (null when it succeeded); `failed` lists the error
// boxes of the view on screen as {code, inDetail}.
// The failed panes of the open view, for retryPlan: its error boxes (dom.mjs errorBox carries the
// code) that are on screen. A box inside a hidden part shows nothing that is failing now (a
// Documents preview that has recovered used to leave one) and is never a reason to read the view again.
export function failedPanes(view, detail) {
  return [...view.querySelectorAll('.error[data-code]')].filter((box) => !box.closest('[hidden]'))
    .map((box) => ({ code: box.dataset.code, inDetail: Boolean(detail) && detail.contains(box) }));
}

export function retryPlan({ fatalCode, view, ready, failed, search = null }, once) {
  if (fatalCode !== null) return PASSING_CODES.has(fatalCode) ? 'restart' : null;
  const passing = failed.filter((box) => PASSING_CODES.has(box.code));
  const asking = search !== null && PASSING_CODES.has(search);
  if ((!passing.length && !asking) || !ready) return null;
  if (!once.take()) return null;
  if (!passing.length) return 'search';
  return view === 'focus' && passing.every((box) => box.inDetail) ? 'detail' : 'all';
}

// The number on the Review tab is read whichever tab is open, and a read of it that fails while
// another tab is open shows no error box: the tab just has no number, and nothing above counts it.
// When the status is OK again it is asked for once more, if it failed for a reason that passes by
// itself (`failure` is the error code of the last read, or null). One retry per action of the viewer
// (`once`), as for the panes. The open Review tab shows the failure in its lanes, which retryPlan reads.
export function badgeRetry({ view, failure }, once) {
  if (view === 'review' || failure === null || !PASSING_CODES.has(failure)) return false;
  return once.take();
}

// The count of Nodes in the bar of the first tab is the one way to the list of every Node. A count of 0
// is text that opens nothing, as every 0 of Home and of the lists is (the page's one rule for 0): the
// button is switched off, so it takes neither a press nor the keyboard and is drawn as the text beside
// it (app.css), and it loses the hint that says it opens the list (`title`).
export function showNodeCount(button, label, count, title) {
  button.textContent = `${label} ${count}`;
  button.disabled = !(count > 0);
  if (button.disabled) button.removeAttribute('title');
  else button.setAttribute('title', title);
}

// What the page's one background read (the number on the Review tab, read whichever tab is open, while
// the server answers one Core read at a time) waits for when the page starts: what the centre of the
// first tab draws first (`first()`: the answer of the Node an address named, or a list's first page),
// the first list on the Review tab (`review.listed`).
// The other tabs ask for what they show themselves, and nothing of theirs waits behind it. No tab's
// start reads /api/bulk: the Overview asks for it when it is opened, after its own answer.
export function firstDrawn(view, first, review) {
  if (view === 'focus') return first();
  return view === 'review' ? review.listed : Promise.resolve();
}

// The lens a target opens with when the way it was opened names none (an address names its own lens):
// the one place that decides it (lens-contract.json `values.lens`). The entry
// decides: a row of the workflows list opens the workflow with Reach down, a row of the rules
// list (and a rule the search found as a rule) the rule's scope, and every other way in opens
// Connections: a walk from a row of the screen or along its path (`walk`), a link of the page, another
// tab, a row of any other list or of the Nodes opened last (`link`), and a Node the search found
// (`search`). Where a Node came from (source-contract.json `lensEntries`): a Node opened from a row of
// document Focus (`doc`), of input batch Focus (`batch`) or of the Source lens (`source`) opens with the
// Source lens; one opened from ChangeSet Focus (`change`) or from the head of the list of a Node's history
// (`changes`) opens at Connections. `kind` and `layer` are given and not read, so that another answer
// changes this function alone. Returns 'connections', 'down', 'up', 'scope' or 'source'.
export const LENS_ENTRIES = { walk: 'connections', link: 'connections', search: 'connections', workflows: 'down', rules: 'scope',
  doc: 'source', batch: 'source', source: 'source', change: 'connections', changes: 'connections' };
export function defaultLens({ kind, layer, entry } = {}) {
  return Object.hasOwn(LENS_ENTRIES, entry) ? LENS_ENTRIES[entry] : 'connections';
}

// An Artifact ID: the ID of a file. The map drew files once, and #flow/<artifact id> named one.
export function isFileId(id) {
  return /^a_/.test(String(id || ''));
}

// Where an alias address leads (#flow, #flow/<id>, #explore[/<id>]), by the ID it names: none is the
// start of the Connections tab (Home), the ID of a file is that
// file on the Connections screen, and anything else is taken for a Node (the Connections screen says so
// itself when the model has no such Node, or when the text is no ID at all).
export function movedAddress(id) {
  if (!id) return '#focus';
  return isFileId(id) ? `#focus/file/${id}` : `#focus/node/${id}`;
}

// What an address names. The first tab has two centres: the Connections screen (#focus,
// #focus/node/<id>, #focus/rule/<id>, #focus/file/<id>) and a list of the model (#find/<kind>?<arguments>, find.mjs). An alias
// address names what movedAddress says, and `rewrite` is the address the page puts in its place
// (the entry is replaced, so Back never returns to the alias). An address that names no tab is the
// Connections screen's start.
// {view, parts} for the other tabs; {view: 'focus', center: 'focus', parts} (the parts after #focus);
// {view: 'focus', center: 'find'} (the list screen reads the address itself, part by part).
export const TABS = ['focus', 'overview', 'structure', 'steps', 'docs', 'review'];
export function addressOf(hash) {
  if (isFindAddress(hash)) return { view: 'focus', center: 'find' };
  const [view, ...parts] = String(hash || '').replace(/^#/, '').split('/');
  if (view === 'flow' || view === 'explore') {
    const rewrite = movedAddress(parts[0] || null);
    return { ...addressOf(rewrite), rewrite };
  }
  if (view !== 'focus' && TABS.includes(view)) return { view, parts };
  return { view: 'focus', center: 'focus', parts: view === 'focus' ? parts : [] };
}

// Where a page without an address starts: the server says it (`landing`, the content of the page's
// inspan-landing meta: 'overview' when it was started with a ledger, else 'focus'). An address wins.
// Returns the address to write, or null when the page stays where it is (the Connections tab's start).
export function landingAddress(hash, landing) {
  return !hash && landing === 'overview' ? '#overview' : null;
}

// What a tab's button writes into the history when the address in the bar is not that tab's already:
// one new entry with the address of what the tab shows. The entry of the Connections screen carries
// the path walked as its state (`focus.entry`): a reload on that entry, or Back to it after the screen
// showed something else, brings the path back from there. With a list as the centre the address is the
// list's, and the entry carries how far its rows were scrolled (`find.entry`).
// page = {center, focus, find, overview, structure, steps, review}: the first tab's centre and the screens (the
// other tabs' may not be made yet). nav: focus.mjs browserTrail().
export function writeTabEntry(view, { center, focus, find, overview, structure, steps, review }, nav) {
  const first = view === 'focus' && center === 'focus';
  const list = view === 'focus' && center === 'find';
  const hash = first ? focus.address : list ? find.address
    : view === 'overview' && overview && overview.selected ? `#overview/${overview.selected}`
      : view === 'structure' && structure && structure.route ? `#structure/${structure.route}`
      : view === 'steps' && steps && steps.route ? `#steps/${steps.route}`
        : view === 'review' && review ? review.address : `#${view}`;
  if (nav.read() !== hash) nav.push(hash, first ? focus.entry : list ? find.entry : null);
}

// What the centre of the first tab draws first, as a promise the page's background read waits for
// (firstDrawn): the first page of a list, or the answer of the Node an address named and then, on the
// tab's start, Home's numbers when they are being read.
// screens = {focus, home, find}.
export function firstOfCenter(center, { focus, home, find }) {
  if (center === 'find') return find.first;
  return focus.first.then(() => (home.asking ? home.first : undefined));
}

// The first tab's centre changed under the keyboard (a row of a list opened its Node; Back, Forward or an
// address showed another screen): the control that had the keyboard is hidden with its screen, so the
// keyboard goes to the heading of the screen that is shown now, as it does after a move inside a screen.
// A keyboard that was anywhere else stays where it is.
export function keyboardToCenter(left, shown) {
  const el = document.activeElement;
  if (!el || !left.contains(el)) return false;
  const title = shown.querySelector('[data-act=title]');
  if (title) title.focus({ preventScroll: true });
  return Boolean(title);
}

// The address changed under the keyboard and the control that had it (`held`, taken before the page read the
// address) went with the tab or the screen it stood in: a link of one tab to another (`검토 ›`, a card's
// row in Focus), or Back and Forward between two tabs or two centres. When no screen gave the keyboard a
// place of its own, it goes to `heading` (the heading of what is shown now). A keyboard anywhere else (a
// tab's button, the search box) stays where it is.
export function keyboardToShown(held, heading, doc = document) {
  if (!held || held === doc.body || !heading || !held.closest || !held.closest('[hidden]')) return false;
  const now = doc.activeElement;
  if (now && now !== held && now !== doc.body) return false; // a screen placed it already
  heading.focus({ preventScroll: true });
  return doc.activeElement === heading;
}

// A row of the first tab's centre opened something in the details (a broken record of a list): a narrow
// window hides the centre with the row, so the details take the keyboard once they are drawn. A wide window
// shows both, and the row keeps it.
export function detailsTakeKeyboard(held, center, narrow) {
  return Boolean(narrow && held && center && center.contains(held));
}

// The controls that open a tab: each tab's button. The first tab's button has a rule of its own
// (`openFirstTab`: the tab comes back with the list it showed, when a list was its centre).
// tabs = {view: its button}; page = {openFirstTab(), openTab(view)}.
export function wireTabs(tabs, { openFirstTab, openTab }) {
  for (const [view, button] of Object.entries(tabs)) button.addEventListener('click', () => (view === 'focus' ? openFirstTab() : openTab(view)));
}

// The page's status monitor: the recovery banner marks the body, and every return to OK reads the
// failed panes again (`retry`); their snapshot did not change, so nothing else would.
export function pageStatus({ toast, body, retry }) {
  return new StatusMonitor({ toast, onRecovery: (on) => body.classList.toggle('recovery', on), onRecovered: retry });
}

// The search box lists the last Nodes the viewer opened, wherever they were opened. `panel` is the
// details panel that was asked for `nodeId`: a Node it read is reported, a broken record or a failed
// read is not, and a Node the model no longer has (NOT_FOUND) leaves the list.
export function reportOpened(search, panel, nodeId) {
  if (!search || panel.nodeId !== nodeId) return;
  const node = openedNode(panel.payload ? panel.payload.result : null, nodeId);
  if (node) search.remember(node);
  else if (panel.error && panel.error.code === 'NOT_FOUND') search.forget(nodeId);
}

// A Node chosen in the search box opens like a row of a list: the Connections screen shows it, and what
// it opened takes the focus the box gave up, unless the viewer picked something else meanwhile or went
// on in the box (a new text, a key): then the focus, and the list under the box, stay theirs. `tab` is
// the details tab a document section asks for (its Nodes show their source): `pane(tab)` is the details
// pane for those, the heading of the Connections screen for a Node row. The Node opens with the lens of
// the entry `search` (defaultLens): the search answer does not say whether a Node is a rule (its rows
// carry no appliesTo), so a rule found here opens at Connections, one press from its Rule scope.
// page = {state, select(id, {tab, entry}), pane(tab), searching()}.
export async function openSearchPick(node, tab, page) {
  await page.select(node.id, { tab, entry: 'search' });
  const pane = page.pane(tab);
  if (pane && page.state.selected === node.id && !page.searching()) pane.focus();
}

// A file, a ChangeSet or the document of a section chosen in the search box: its screen at its address
// (#focus/file/<id>, #focus/change/<id>, #focus/doc/<id>; a new entry), and its heading takes the focus the
// box gave up, unless the viewer went on in the box. The screen draws its heading at once.
// page = {open(hash): the page at that address, pane(): the heading of the Connections screen, searching()}.
export function openSearchAddress(hash, page) {
  page.open(hash);
  const pane = page.pane();
  if (pane && !page.searching()) pane.focus();
}

// Opens the lane, child and step a #steps address names, once the steps screen has drawn. The
// screen's load can end after the viewer left for another tab: the address is then that tab's
// (#focus/node/<id>, #overview/<id>), so it is read only while the steps tab is the open one.
export function readStepsAddress(steps, view, hash) {
  if (view !== 'steps' || !isStepsAddress(hash) || !steps || !steps.list) return false;
  const parts = hash.replace(/^#/, '').split('/').slice(1);
  if (stepsRoute(parseStepsRoute(parts)) === steps.route) return false;
  steps.openRoute(parts, { push: false, scroll: true });
  return true;
}

// Opens what a #review address names (#review, #review/pair/Lx-Ly[/<type>], #review/node/<id>,
// #review/view/<list>), when it is not what the Review tab shows already. Only while that tab is the
// open one: after the viewer left, the address is another tab's and is neither read nor rewritten
// from here. Returns whether the screen was told to open something.
export function readReviewAddress(review, view, hash) {
  if (view !== 'review' || !isReviewAddress(hash) || !review) return false;
  const parts = hash.replace(/^#/, '').split('/').slice(1);
  const { scope, miss } = parseReviewRoute(parts);
  if (!miss && reviewRoute(scope) === review.route) return false;
  review.openRoute(parts, { push: false });
  return true;
}

// The language select of the header. A change of the language loads the page anew (i18n.mjs
// setLanguage), which leaves the keyboard on the page body. When the select had the keyboard, the
// tab's own storage remembers that for the page that loads next, and that page gives it back, once.
// `storage()` is the tab's sessionStorage; a browser that blocks it throws, and the keyboard then
// starts at the top of the page as it did before.
export const LANG_FOCUS = 'inspan:lang-focus';
export function languageSelect(select, { setLanguage, storage, doc = document }) {
  let kept = false;
  try {
    kept = storage().getItem(LANG_FOCUS) === '1';
    storage().removeItem(LANG_FOCUS);
  } catch {
    kept = false;
  }
  if (kept) select.focus();
  select.addEventListener('change', () => {
    try {
      if (doc.activeElement === select) storage().setItem(LANG_FOCUS, '1');
    } catch {
      // nothing is remembered
    }
    setLanguage(select.value);
  });
}

// A control that hides once its action is done (the "model changed" button after the reload) would
// drop the keyboard to the page body. When the focus was on it and it is gone afterwards, the
// focus goes to the heading of the open view, from where Tab walks into that view. A control that
// is still there (the action failed) keeps the focus.
export async function keepFocus(control, action, heading, doc = document) {
  const held = doc.activeElement === control;
  try {
    await action();
  } finally {
    const lost = doc.activeElement === control || doc.activeElement === doc.body || !doc.activeElement;
    if (held && control.hidden && lost && heading) heading.focus({ preventScroll: true });
  }
}
