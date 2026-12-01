// Bootstrap and the first tab (Connections): the connections of one Node <-> details, search, routing.
// Other tabs open a Node here. Without a Node the tab shows the model in numbers (Home), and a number
// opens its list in the tab's centre (find.mjs); there is no list of every Node beside it.
// The page reads the project's facts (/api/project) when it starts and nothing else of the model: each
// tab asks for what it shows when it is opened. The alias addresses #flow and #explore lead to what they
// name on this tab (wiring.mjs movedAddress).
import { api } from './api.mjs';
import { $, $$, clear, h, short } from './dom.mjs';
import { DetailPanel } from './detail.mjs';
import { DocsScreen } from './docs.mjs';
import { FindScreen, HomeScreen } from './find.mjs';
import { OpenItemsCard } from './open-items.mjs';
import { PendingSlot, stackCards } from './pending.mjs';
import { FocusScreen, browserTrail, fileAddress, otherAddress } from './focus.mjs';
import { ReviewScreen, browserNarrow, isReviewAddress } from './review.mjs';
import { StepsScreen } from './steps.mjs';
import { StructureScreen } from './structure.mjs';
import { OverviewScreen } from './overview.mjs';
import { dropBulk } from './bulk.mjs';
import { SearchBox } from './search.mjs';
import { Panels, Resizer } from './panels.mjs';
import { RetryOnce, TABS, addressOf, badgeRetry, defaultLens, detailsTakeKeyboard, failedPanes, firstDrawn, firstOfCenter, keepFocus, keyboardToCenter, keyboardToShown, landingAddress,
  markTab, openSearchAddress, openSearchPick, pageStatus, paneFailed, projectFacts, languageSelect, readReviewAddress, readStepsAddress, readsStatus, reportOpened,
  retryPlan, showNodeCount, wireTabs, writeTabEntry } from './wiring.mjs';
import { ERROR_POLICY, LANG, LANGUAGES, S, errorMessage, setLanguage } from './i18n.mjs';

// The first tab's side column: the details on the right.
const FLOW_PANELS = { right: { min: 300, max: 760, initial: 480 } };

const state = {
  project: null,
  selected: null, // the Node the details show: the target of the Connections screen
  selectedPath: null, // a broken record the details show by its file (a row of the list of broken records; no ID route)
  view: 'focus',
  center: 'focus', // what the first tab's centre shows: 'focus' (the Connections screen) or 'find' (a list of the model)
};
const VIEWS = TABS; // 'focus' (Connections) first

let detail;
let overview;
let docs;
let focus; // the Connections screen: the first tab's centre
let home; // the model in numbers, in the start of the Connections screen (find.mjs)
let find; // the list a number opens: the first tab's centre while it shows
let addressed = false; // the page read its first address: Home asks for its numbers only from then on, and only where it is shown
const nav = browserTrail(); // the page's address and history, as the rules of wiring.mjs write them
let panels; // the first tab's side panels
let steps;
let structure; // the Structure tab: the business flows, one flow's chart, the Nodes by layer, a Node's steps
let review; // the Review tab: suggested Edges to decide on, and the draft of decisions
let status;
let search; // the top-bar search box; it lists the Nodes opened last
const retryOnce = new RetryOnce(); // one automatic retry of failed panes per action of the viewer
const badgeOnce = new RetryOnce(); // and one of the number on the Review tab, when it failed behind another tab

// Messages under the top bar. Tones: '' (short confirmations), 'info' and 'err' (stay longer;
// hovering keeps them open). Every toast has a close button.
const TOAST_MS = { '': 2600, ok: 2600, info: 7000, err: 8000 };

function toast(message, tone = '') {
  const box = $('#toast');
  const close = () => clear(box);
  const item = h('div', { class: `toast ${tone}`, role: tone === 'err' ? 'alert' : 'status' },
    h('span', { class: 'msg' }, message),
    h('button', { type: 'button', class: 'close', 'aria-label': S.closeToast, title: S.closeToast, onclick: close }, '×'));
  const arm = () => { clearTimeout(toast.timer); toast.timer = setTimeout(close, TOAST_MS[tone] ?? TOAST_MS['']); };
  item.addEventListener('mouseenter', () => clearTimeout(toast.timer));
  item.addEventListener('mouseleave', arm);
  clear(box, item);
  arm();
}

function showError(error) {
  if (error.code === 'ABORTED') return; // a newer request replaced this one
  toast(`${errorMessage(error.code, error.message)} (${error.code || 'ERROR'})`, 'err');
  if (readsStatus(error.code) && status) status.poll(); // show the banner or the badge now, not at the next poll (wiring.mjs)
}

// The first load failed: say why and offer the action the error policy names.
function showFatal(error) {
  const policy = ERROR_POLICY[error.code] || {};
  const box = $('#load-error');
  clear(box, h('strong', null, S.loadFailed), h('p', null, errorMessage(error.code, error.message)),
    h('p', { class: 'note' }, h('code', null, error.code || 'ERROR'), ' ', error.message || ''),
    policy.action === 'recover' ? null : h('button', { type: 'button', class: 'primary', onclick: () => location.reload() }, S.retry));
  box.dataset.code = error.code || '';
  box.hidden = false;
}

// The status is OK again after busy, recovery or no connection. A pane that failed meanwhile
// keeps its error box: the snapshot did not change, so "model changed" stays off and nothing
// else would read it again. The view on screen is read once more (wiring.mjs retryPlan says what,
// and stops after one retry until the viewer acts); a hidden view reads again when it is shown.
function retryFailed() {
  const fatal = $('#load-error');
  const plan = retryPlan({ fatalCode: fatal.hidden ? null : fatal.dataset.code || '', view: state.view, ready: Boolean(focus),
    failed: fatal.hidden ? failedPanes($(`#view-${state.view}`), $('#detail')) : [], // only what is on screen
    search: search ? search.failure : null }, retryOnce);
  if (plan === 'restart') location.reload();
  else if (plan === 'all') reloadAll().catch(showError);
  else if (plan === 'detail' && state.selected) showDetail(state.selected);
  else if (plan === 'detail' && state.selectedPath) detail.showBroken(state.selectedPath);
  if (plan === 'search' || plan === 'detail') search.retry(); // 'all' asks the box again itself (search.invalidate)
  // The number on the Review tab, when its read failed behind another tab ('all' reads it with the rest).
  if (plan !== 'restart' && plan !== 'all' && review && badgeRetry({ view: state.view, failure: review.countFailure }, badgeOnce)) review.recount();
}

// --- routing ------------------------------------------------------------------------------
// The first tab's centre: the Connections screen or a list of the model. The path of the Connections
// screen shows only with that screen.
function showCenter(center) {
  state.center = center;
  const one = center === 'focus';
  for (const [id, shown] of [['#focus-bar', one], ['#focus-screen', one], ['#find-screen', center === 'find']]) $(id).hidden = !shown;
}

// The first tab opens on the Connections screen unless a list is asked for (`center: 'find'`).
function setView(view, { push = true, center = 'focus' } = {}) {
  if (find && (view !== 'focus' || center !== 'find')) find.keep(); // a list that is left keeps its scroll with its history entry
  state.view = view;
  if (view === 'focus') showCenter(center);
  for (const name of VIEWS) {
    $(`#view-${name}`).hidden = name !== view;
    markTab($(`#nav-${name}`), name === view);
  }
  const title = $('#view-title'); // the heading that names the open view (absent in an older index.html)
  if (title) title.textContent = S.views[view];
  // The tab button's history entry: the address of what the tab shows, and the Connections screen's path (wiring.mjs).
  if (push) writeTabEntry(view, { center: state.center, focus, find, overview, structure, steps, review }, nav);
  if (view === 'focus') (state.center === 'find' ? find.show() : focus.show());
  if (view === 'overview') overview.show();
  if (view === 'structure') structure.show(); // what the address names (#structure/...), else what it showed last
  if (view === 'steps') steps.show().then(() => readStepsHash());
  if (view === 'docs') docs.show();
  if (view === 'review' && !readReviewHash()) review.show(); // an address that names something else opens that
  if (view !== 'review' && review) review.recount(); // its number, when the last read of it failed: the viewer opened a tab
}

// What the address names (wiring.mjs addressOf): a tab, the Connections screen (#focus,
// #focus/node/<id>[/down|/up|/source], #focus/rule/<id>, #focus/file/<id>, #focus/doc/<id>, #focus/batch/<id>,
// #focus/change/<id>) or a list of the model (#find/...).
// An alias address (#flow,
// #flow/<id>, #explore) is replaced by the address of what it names, in the same history entry.
function readHash() {
  const to = addressOf(location.hash);
  if (to.rewrite) history.replaceState(null, '', to.rewrite);
  if (to.center === 'find') {
    setView('focus', { push: false, center: 'find' });
    find.openRoute(location.hash);
    setMobileTab('center');
    keyboardToCenter($('#focus-screen'), $('#find-screen'));
    return;
  }
  if (to.view === 'overview') {
    const nodeId = to.parts[0] || null;
    setView(to.view, { push: false });
    if (overview && nodeId !== overview.selected) overview.select(nodeId, { push: false });
    return;
  }
  if (to.view === 'steps') {
    setView(to.view, { push: false });
    readStepsHash();
    return;
  }
  if (to.view === 'structure') return setView(to.view, { push: false }); // the screen reads the address itself
  if (to.view === 'docs' || to.view === 'review') return setView(to.view, { push: false });
  setView('focus', { push: false });
  showFocusRoute(to.parts);
}

// readHash after Back, Forward or a link of the page: a control that had the keyboard and went with the tab
// or the centre it stood in hands it to the heading of what is shown now (wiring.mjs keyboardToShown).
function readAddress() {
  const held = document.activeElement;
  readHash();
  const shown = state.view === 'focus' ? $(`#${state.center}-screen [data-act=title]`) : null;
  keyboardToShown(held, shown || $('#view-title'));
}

// The Connections screen at what the parts after #focus name, and the details beside it.
function showFocusRoute(parts) {
  focus.openRoute(parts);
  followTarget(focus.target);
  setMobileTab('center'); // a narrow window shows the screen the address names, not the details beside it
  keyboardToCenter($('#find-screen'), $('#focus-screen'));
}

// The Connections screen shows another Node, or none (a walk, a step back, an address, Back and
// Forward, the screen of a file, a document, an input batch or a ChangeSet): the details follow. A Node
// opened from a file's screen comes with {tab: 'code', file: <its path>}: the details show its Code tab with
// that file marked; one of a document or an input batch with {tab: 'source'}, one of a ChangeSet with
// {tab: 'history'}.
function followTarget(nodeId, { tab, file } = {}) {
  if (nodeId === state.selected && !state.selectedPath && !file) return;
  setShown(nodeId);
  showDetail(nodeId, tab, { opened: true, file });
}

// A list of the model (find.mjs): a number of Home or of the Overview, the counts in the tab's bar, or any
// other place of the page that names a list by its arguments ({kind, ...}). It opens as the first tab's
// centre, under its own address and history entry.
function openList(query) {
  if (state.view !== 'focus' || state.center !== 'find') setView('focus', { push: false, center: 'find' });
  find.open(query);
  setMobileTab('center');
}

// The way back from a list: the start of the Connections tab (Home), as its own history entry.
function openHome() {
  setView('focus', { push: false });
  focus.home();
  setMobileTab('center');
}

// A Node row of a list: that Node on the Connections screen with a new path, as a search pick opens it,
// with the lens of the list's entry (`link`, `workflows`: wiring.mjs defaultLens). The row is hidden with
// its list, so the keyboard goes along to the Node's heading.
function openListNode(nodeId, entry = 'link') {
  const shown = selectNode(nodeId, { entry });
  keyboardToCenter($('#find-screen'), $('#focus-screen'));
  return shown;
}

// A broken record picked in a list of the centre: the details show its file, and the list stays where it is.
function showBrokenRecord(path) {
  setShown(null, path);
  if (detailsTakeKeyboard(document.activeElement, $('#find-screen'), browserNarrow())) detail.restoreFocus = true; // the row hides with the centre
  setMobileTab('detail');
  return detail.showBroken(path);
}

// The broken records of the model as a list: the count in the tab's bar and the Overview's "broken"
// row open the list that Home's own row opens.
function openBroken() {
  openList({ kind: 'broken' });
}

// A broken Edge, View or Artifact record picked on the Overview (no Node and no ID route): the list of
// broken records, with that record's file in the details.
function openBrokenPath(path) {
  openBroken();
  return showBrokenRecord(path);
}

// An address the page itself goes to (a link of a screen to another tab).
function openAddress(hash) {
  if (location.hash !== hash) history.pushState(null, '', hash);
  readAddress();
}

// The lane, child and step in a #steps/<lane>[/<child>][/<n>] hash, once the steps screen has drawn
// and while its tab is still the open one (wiring.mjs).
function readStepsHash() {
  readStepsAddress(steps, state.view, location.hash);
}

// What a #review address names, while the Review tab is the open one (wiring.mjs).
function readReviewHash() {
  return readReviewAddress(review, state.view, location.hash);
}

// --- data ---------------------------------------------------------------------------------
// "Model changed", and the retry of what failed: the project's facts again (the snapshot the page
// stands on from then), then every screen is read again where it is shown, or marked to be read when
// it is shown next. Nothing of the whole model is read here: no list of every Node, no /api/bulk.
async function reloadAll() {
  detail.reset();
  if (overview.detail) overview.detail.reset();
  overview.hash = null;
  steps.hash = null;
  structure.reset();
  await loadProject();
  dropBulk(); // the Overview asks for /api/bulk again when it is drawn next; no other tab reads it
  if (state.selected) showDetail(state.selected);
  else if (state.selectedPath) detail.showBroken(state.selectedPath);
  docs.invalidate();
  search.invalidate(); // rows drawn before this refresh answer the older snapshot
  review.reload(); // the number on its tab now, its list when it is the open tab; the draft stays
  home.reload(); // the numbers of the model again, when they are on screen (else when they are shown next)
  find.reload(); // the list of the centre again, at its page (when it is shown, if it is not now)
  focus.reload(); // the Node on the Connections screen again, with its path (when the tab is shown, if it is not now)
  if (state.view === 'overview') overview.show(true);
  if (state.view === 'steps') steps.show(true);
  if (state.view === 'structure') structure.show(true);
  if (state.view === 'docs') docs.show(true);
}

// The project's facts, and what the page shows of them outside the tabs: the name, the snapshot the page
// stands on (the status poll compares it: "model changed"), and the counts in the bar of the first tab.
// The Node count opens the list of every Node and the broken count the list of the broken records; both
// numbers are the totals of those lists on this snapshot (a list read later says its own total). A count
// of 0 Nodes is text and opens nothing (wiring.mjs showNodeCount).
async function loadProject() {
  const payload = await api('/api/project');
  const r = payload.result;
  state.project = projectFacts(payload, LANG);
  search.useProject(r.projectRoot); // the recent Nodes are this project's own
  $('#project-name').textContent = r.config.project.name;
  $('#project-name').title = r.projectRoot;
  document.title = `${r.config.project.name} — Inspan`;
  status.setLoaded(r.snapshotHash);
  $('#hash').textContent = short(r.snapshotHash);
  $('#hash').title = `snapshotHash ${r.snapshotHash}`;
  showNodeCount($('#node-count'), S.nodes, r.counts.nodes, S.countTitle);
  $('#edge-count').textContent = ` · ${S.edges} ${r.counts.edges}`;
  const broken = r.broken ? r.broken.count : 0;
  document.body.classList.toggle('has-broken', broken > 0);
  const button = $('#broken-count');
  button.hidden = !broken;
  button.textContent = broken ? S.broken.count(broken) : '';
}

// --- selection ----------------------------------------------------------------------------
// What the details show: a Node, or a broken record by its file.
function setShown(nodeId, path = null) {
  state.selected = nodeId;
  state.selectedPath = path;
}

// The details for one Node (or none). `opened`: a pick opened this Node (a row of a list or of the
// Connections screen, search, an address, another tab), so the search box lists it among the recent Nodes once it is read. A
// refresh or a retry draws the Node already open and is not an opening.
// `file`: the path of the file the Node was opened from (a row of a file's screen); its Code tab marks it.
async function showDetail(nodeId, tab, { opened = false, file } = {}) {
  if (!nodeId) return detail.empty();
  await detail.show(nodeId, tab, undefined, { file });
  if (opened) rememberOpened(nodeId, detail);
}

// The search box lists the last Nodes the viewer opened, wherever they were opened. `panel` is the
// details panel that read the Node (wiring.mjs reportOpened: what is kept, and what is dropped).
function rememberOpened(nodeId, panel) {
  reportOpened(search, panel, nodeId);
}

// A Node opened anywhere but on a row of the Connections screen (a row of a list, search, a link of the
// details, another tab): the Connections screen shows it, with a new path and under its own address
// (#focus/node/<id>, one history entry), and the details show it. A broken Node has no connections to
// show, only its record. The page knows the Node by its ID alone until it is read.
// `tab`: the details tab a pick asks for; a narrow window then shows the details, otherwise the
// Connections screen. `write`: how the address is written ('replace' when the Node stands in for the address that led to it). `entry`:
// the way it was opened, which gives the lens it opens with (wiring.mjs defaultLens).
async function selectNode(nodeId, { tab, write = 'push', entry = 'link' } = {}) {
  if (state.view !== 'focus' || state.center !== 'focus') setView('focus', { push: false });
  setShown(nodeId);
  focus.start({ id: nodeId }, { write, entry });
  setMobileTab(tab ? 'detail' : 'center');
  await showDetail(nodeId, tab, { opened: true });
}

// Every other tab and every link of the details opens a Node here.
function openNode(nodeId, tab) {
  return selectNode(nodeId, { tab });
}

// The first tab's button: the tab as it was, with the list it showed when a list was its centre. A
// narrow window shows the tab's centre (Home, a list or a Node), whichever part it showed when the tab was left.
function openFirstTab() {
  setView('focus', { center: state.center === 'find' ? 'find' : 'focus' });
  setMobileTab('center');
}

// --- search -------------------------------------------------------------------------------
// The box is search.mjs (groups, keys, stale-result guard, recent Nodes); here is only what choosing
// a row does: a Node opens on the Connections screen like a row of a list (an Edge opens the Node it starts
// from), a file, a ChangeSet and the document of a section open their screens, and the heading of that
// screen takes the focus the box gives up. A Node under a document section opens on the details tab it
// names, and the details take the focus.
// The page tells the box which Nodes were opened (rememberOpened), from the box or anywhere else;
// the start of the Connections screen lists the same Nodes (the box's own store).
function setupSearch() {
  const screen = (hash) => openSearchAddress(hash, { open: openAddress, pane: () => $('#focus-screen [data-act=title]'), searching: () => search.inUse });
  return new SearchBox($('#search'), $('#search-results'), {
    openNode: (node, { tab } = {}) => openSearchPick(node, tab, {
      state,
      select: selectNode,
      pane: (asked) => (asked ? $('#detail [role=tabpanel]') : $('#focus-screen [data-act=title]')),
      searching: () => search.inUse,
    }),
    openFile: (id) => screen(fileAddress(id)),
    openChange: (id) => screen(otherAddress('change', id)),
    openDocument: (id) => screen(otherAddress('doc', id)),
    onRecent: () => { if (focus) focus.recentChanged(); },
    showError,
  });
}

// A narrow window shows one part of the first tab at a time: its centre or the details.
function setMobileTab(tab) {
  document.body.dataset.mobileTab = tab;
  for (const button of $$('.mobiletabs button')) button.setAttribute('aria-pressed', String(button.dataset.tab === tab));
}

// --- start --------------------------------------------------------------------------------
function lookup(path) {
  return path.split('.').reduce((value, key) => (value ? value[key] : undefined), S);
}

// index.html carries keys, not text: one strings file per language for every visible word.
function applyStrings() {
  document.documentElement.lang = LANG;
  const select = $('#lang');
  clear(select, Object.entries(LANGUAGES).map(([code, name]) => h('option', { value: code, selected: code === LANG }, name)));
  languageSelect(select, { setLanguage, storage: () => sessionStorage });
  for (const el of $$('[data-s]')) el.textContent = lookup(el.dataset.s) ?? el.dataset.s;
  for (const el of $$('[data-s-attr]')) {
    for (const pair of el.dataset.sAttr.split(';')) {
      const [attr, key] = pair.split(':');
      el.setAttribute(attr, lookup(key) ?? key);
    }
  }
}

// Liquid rim of glass toasts (app.css .refract): only Chromium draws an SVG filter behind an element, so only there the
// page gets the class and the displacement map (app.css keeps the plain glass under forced colours and reduced
// transparency). The map is drawn once and stretched to each toast: red moves the backdrop sideways and green up and
// down, 128 is no move; near each edge the backdrop is pulled toward the middle. The band is E/W of the toast's width
// and E/H of its height: about 7 px on a one-line toast 400 px wide, wider on a larger toast.
function liquidRim() {
  if (!navigator.userAgentData) return;
  const W = 400, H = 44, E = 7, canvas = document.createElement('canvas');
  canvas.width = W; canvas.height = H;
  const context = canvas.getContext('2d');
  const image = context.createImageData(W, H);
  const pull = (distance) => Math.max(0, 1 - distance / E) ** 2;
  for (let y = 0; y < H; y += 1) {
    for (let x = 0; x < W; x += 1) {
      const at = (y * W + x) * 4;
      image.data[at] = 128 + 127 * (pull(x + 0.5) - pull(W - x - 0.5));
      image.data[at + 1] = 128 + 127 * (pull(y + 0.5) - pull(H - y - 0.5));
      image.data[at + 2] = 128;
      image.data[at + 3] = 255;
    }
  }
  context.putImageData(image, 0, 0);
  $('#fx-lens-map').setAttribute('href', canvas.toDataURL());
  document.documentElement.classList.add('refract');
}

async function start() {
  applyStrings();
  liquidRim();
  detail = new DetailPanel($('#detail'), {
    onNavigate: (id) => openNode(id),
    toast,
  });
  status = pageStatus({ toast, body: document.body, retry: retryFailed });
  for (const type of ['pointerdown', 'keydown']) document.addEventListener(type, () => { retryOnce.acted(); badgeOnce.acted(); }, true);
  $('#model-changed').addEventListener('click', (event) => keepFocus(event.currentTarget, reloadAll, $('#view-title')).catch(showError));
  $('#node-count').addEventListener('click', () => openList({ kind: 'nodes' })); // the one way to the list of every Node
  $('#broken-count').addEventListener('click', openBroken);
  wireTabs(Object.fromEntries(VIEWS.map((name) => [name, $(`#nav-${name}`)])), { openFirstTab, openTab: (name) => setView(name) });
  for (const button of $$('.mobiletabs button')) button.addEventListener('click', () => setMobileTab(button.dataset.tab));
  search = setupSearch();
  setMobileTab('center'); // a narrow window starts on the tab's centre
  try {
    await loadProject();
  } catch (error) {
    status.start(true);
    showFatal(error);
    return;
  }
  // The Review tab at the address an answer names; the names of the Nodes a break's entry knows go with it.
  const openReview = (address, names = []) => {
    if (!isReviewAddress(address)) return;
    review.knowNames(names);
    openAddress(address);
  };
  home = new HomeScreen({
    within: $('#focus-screen'),
    isOpen: () => addressed && state.view === 'focus' && state.center === 'focus',
    layerNames: () => state.project.layerNames,
    openList,
    openReview,
    onFailure: (error) => paneFailed(error, status),
    onSnapshot: (hash) => status.saw(hash), // numbers of another snapshot than the page's: "model changed" lights now, not at the next poll
    // `inspan open-items` under the numbers, read after each answer of Home: the same card as the Overview's.
    // The pending-approval card first (a server without a ledger lands here, not on the Overview that has it).
    // Its [Review] panel approves and applies as the person here; after an apply the page reads the model again.
    card: stackCards(new PendingSlot({ toast, openReview: () => openAddress('#review'), onApplied: () => reloadAll().catch(showError) }),
      new OpenItemsCard({ onCopied: toast, openReview: () => openAddress('#review') })),
  });
  focus = new FocusScreen($('#focus-screen'), {
    bar: $('#focus-bar'),
    isOpen: () => state.view === 'focus' && state.center === 'focus',
    layerNames: () => state.project.layerNames,
    recent: () => search.recent, // the search box's store of the Nodes opened last: there is no second one
    onTarget: followTarget,
    openSearch: () => $('#search').focus(),
    openReview,
    onFailure: (error) => paneFailed(error, status),
    home: () => home.element(), // the start of the screen shows the model in numbers under its search button
    defaultLens, // the lens a Node opens with, by the way it was opened: one rule for the page
    openList, // a number of a ladder or of a rule's scope opens its list
    onSnapshot: (hash) => status.saw(hash), // a Node, a ladder, a scope or a file of another snapshot than the page's: "model changed" lights now
    toast, // the command of a rule's scope or of a file's rules is copied with a notice
  });
  find = new FindScreen($('#find-screen'), {
    nav,
    isOpen: () => state.view === 'focus' && state.center === 'find',
    layerNames: () => state.project.layerNames,
    openHome,
    openNode: openListNode,
    openAddress, // a Node at the lens an address names: a list of the reach goes back to its ladder
    openBroken: showBrokenRecord,
    openReview,
    onFailure: (error) => paneFailed(error, status),
    onSnapshot: (hash) => status.saw(hash), // a list of another snapshot than the page's (and than the Home it was opened from)
    toast,
  });
  panels = new Panels({
    main: $('#view-focus'),
    splitters: { right: $('#split-right') },
    toggles: { right: $('#toggle-right') },
    labels: S.panelToggle,
    ranges: FLOW_PANELS,
    store: 'inspan:flow-panels', // a state saved while the tab had a list on its left is read for its right side only
  });
  const drawerRoot = $('#ov-drawer'); // absent when a server started before this element existed serves the older index.html
  const drawerSplit = $('#split-ov');
  if (drawerRoot && drawerSplit) {
    new Resizer({ main: $('#view-overview'), splitter: drawerSplit, variable: '--ov-w', store: 'inspan:overview-drawer',
      range: { min: 280, max: 720, initial: 380 } });
  }
  overview = new OverviewScreen($('#overview-grid'), {
    layerNames: state.project.layerNames,
    openList, // a number that names a set of Nodes opens the list of that set (find.mjs), as a number of Home does
    openNode,
    openReview: () => openAddress('#review'),
    openAddress, // a document, a batch or a ChangeSet of a card in Focus (#focus/doc|batch|change/<id>)
    openReport: () => { setView('docs'); docs.select('report', 'design-status'); },
    openBroken,
    openBrokenPath,
    onOpened: (id) => rememberOpened(id, overview.detail),
    toast,
    drawer: drawerRoot ? { root: drawerRoot, body: $('#ov-detail'), open: $('#ov-open-flow'), close: $('#ov-drawer-close'),
      splitter: drawerSplit } : null,
    harness: $('#ov-harness'),
    // Open items in two groups, the card Home draws too (one renderer, one source: open_items.owner).
    work: new OpenItemsCard({ onCopied: toast, openReview: () => openAddress('#review'), span: 'span12', name: 'open-items-overview' }),
    onApplied: () => reloadAll().catch(showError), // the pending card applied a ChangeSet: every screen reads the model again
  });
  docs = new DocsScreen($('#view-docs'), { project: state.project, toast });
  steps = new StepsScreen($('#view-steps'), {
    openNode: (id) => openNode(id),
    openFlow: (id) => openNode(id),
    toast,
    layerNames: state.project.layerNames,
  });
  structure = new StructureScreen($('#view-structure'), {
    layerNames: state.project.layerNames,
    openNode: (id) => openNode(id),
    onOpened: (id) => rememberOpened(id, structure.detail),
    toast,
  });
  review = new ReviewScreen($('#view-review'), {
    tab: $('#nav-review'),
    project: () => state.project,
    isOpen: () => state.view === 'review',
    openNode: (id) => openNode(id),
    openAddress, // the way back from the review entry of a break to its reach
    toast,
    onFailure: (error) => paneFailed(error, status),
    // A batch prepared or abandoned and a defer recorded change the work folder, not the model, so no
    // "model changed" follows. Home's review entries and the rows of a list count from that folder:
    // both are read again when they are shown next (the Review tab is the one on screen now).
    onWrite: () => { home.reload(); find.reload(); },
  });
  // An address that changes while the page starts waits for the screens: the page listens for it only now,
  // and reads the address itself below.
  window.addEventListener('popstate', readAddress);
  window.addEventListener('hashchange', readAddress);
  // Nothing of the model is read here: no tab reads the whole Node set or /api/bulk when the page starts.
  status.start(true);
  // The first screen is the one the server names (wiring.mjs landingAddress): the overview, where the
  // document card is, when it was started with --ledger, else the Connections tab. An address wins.
  addressed = true; // from here on the start of the Connections screen may ask for Home's numbers
  const landing = document.querySelector('meta[name="inspan-landing"]');
  const landed = landingAddress(location.hash, landing ? landing.content : null);
  if (landed) history.replaceState(null, '', landed);
  readHash();
  // The number on the Review tab is read whichever tab is open, while the server answers one Core read
  // at a time: it is asked for once the Connections screen has the answer of its Node and of Home's
  // numbers (or a list its first page, when an address opened one) or the Review tab's first list its
  // answer, so none of those waits behind it (wiring.mjs firstDrawn, firstOfCenter).
  // /api/bulk is not asked for here at all: the Overview reads it when that tab is opened (overview.mjs).
  firstDrawn(state.view, () => firstOfCenter(state.center, { focus, home, find }), review).finally(() => { review.count(); });
}

start();
