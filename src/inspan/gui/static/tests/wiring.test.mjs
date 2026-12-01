// The page's rules between its parts (wiring.mjs), run with stand-ins for the parts. app.mjs starts
// the page when it is imported, so it cannot run here: the last test pins that it calls each rule
// with the page's own parts.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { outPath } from '../docs.mjs';
import { S } from '../i18n.mjs';
import { fileAddress, focusAddress, otherAddress, parseFocusRoute } from '../focus.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { LANG_FOCUS, RetryOnce, TABS, addressOf, badgeRetry, detailsTakeKeyboard, failedPanes, firstDrawn, isFileId, keepFocus, keyboardToShown, landingAddress, languageSelect,
  markTab, movedAddress, openSearchAddress, openSearchPick, pageStatus, paneFailed,
  projectFacts, readReviewAddress, readStepsAddress, readsStatus, reportOpened, retryPlan, showNodeCount, wireTabs, writeTabEntry } from '../wiring.mjs';
import { flushFocus, installDom, settled } from './fake-dom.mjs';
import { WHOLE, fakeNav, mount } from './focus-standin.mjs';

test('the Node count of the bar is a button that opens the list of every Node, and a count of 0 is text that opens nothing: the page\'s one rule for 0', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const button = dom.el('button');
  const other = dom.el('button');
  dom.document.body.append(button, other);
  const title = 'Every Node of the model. Opens their list.';
  const state = () => [button.textContent, button.disabled, button.getAttribute('title')];
  showNodeCount(button, 'Nodes', 171, title);
  assert.deepEqual(state(), ['Nodes 171', false, title]);
  button.focus();
  assert.equal(dom.document.activeElement, button, 'a count above 0 is a control');
  other.focus();
  showNodeCount(button, 'Nodes', 0, title);
  assert.deepEqual(state(), ['Nodes 0', true, null], '0 is shown, switched off, and no longer says that it opens a list');
  button.focus();
  assert.equal(dom.document.activeElement, other, 'the keyboard does not stop on it');
  showNodeCount(button, 'Nodes', 2, title); // "model changed": the model has Nodes now
  assert.deepEqual(state(), ['Nodes 2', false, title]);
  // A switched-off count is drawn as the text beside it, not as a link.
  assert.match(readFileSync(new URL('../app.css', import.meta.url), 'utf8'), /\n\.modelcount button\.link:disabled \{ color: inherit; text-decoration: none; cursor: default; \}/);
});

test('the tabs get the absolute export folder with the project facts, so a printed --out works from any folder', () => {
  const payload = { result: { projectRoot: '/work/app', counts: { nodes: 3 }, config: { project: { name: 'Demo' } } },
    gui: { layerNames: { en: { L1: 'Business' }, ko: { L1: '업무' } }, cliProject: "--project '/work/app'",
      exportRelative: 'design/docs', exportDir: '/work/app/design/docs' } };
  const project = projectFacts(payload, 'ko');
  assert.equal(project.exportDir, '/work/app/design/docs');
  assert.deepEqual([project.projectRoot, project.cliProject, project.exportRelative, project.layerNames.L1],
    ['/work/app', "--project '/work/app'", 'design/docs', '업무']);
  assert.equal(outPath(project, 'overview.md'), '/work/app/design/docs/overview.md', 'the command card prints the absolute file');
  assert.equal(projectFacts(payload, 'fr').layerNames.L1, 'Business', 'a language without names falls back to English');
});

test('the project facts say whether the server prepares batches as the server said it: not at all, off, or on', () => {
  const payload = (gui) => ({ result: { projectRoot: '/work/app' }, gui: { layerNames: { en: {} }, ...gui } });
  assert.equal(projectFacts(payload({}), 'en').edit, undefined, 'a server of this stage does not say gui.edit');
  assert.equal('edit' in projectFacts(payload({}), 'en'), true);
  assert.equal(projectFacts(payload({ edit: false }), 'en').edit, false, 'started with --read-only');
  assert.equal(projectFacts(payload({ edit: true }), 'en').edit, true);
});

test('failed panes are read again when the status is back, once per action of the viewer', () => {
  const once = new RetryOnce();
  const detail = (code) => ({ code, inDetail: true });
  const page = (failed, extra = {}) => ({ fatalCode: null, view: 'focus', ready: true, failed, ...extra });
  assert.equal(retryPlan(page([]), once), null, 'nothing failed');
  assert.equal(retryPlan(page([detail('NOT_FOUND')]), once), null, 'an error the viewer has to fix is not read again');
  // A read slower than the request limit: TIMEOUT, the server turns busy by itself, then OK again.
  assert.equal(retryPlan(page([detail('TIMEOUT')]), once), 'detail', 'only the details failed: the Connections screen keeps its Node and its path');
  assert.equal(retryPlan(page([detail('TIMEOUT')]), once), null, 'the retry failed the same way: no loop');
  assert.equal(retryPlan(page([detail('TIMEOUT')]), once), null);
  once.acted(); // the viewer pressed a key or a button
  assert.equal(retryPlan(page([detail('TIMEOUT')]), once), 'detail');
  // The check with nothing to read does not use the retry up.
  once.acted();
  assert.equal(retryPlan(page([]), once), null);
  assert.equal(retryPlan(page([detail('NOT_FOUND')]), once), null);
  assert.equal(retryPlan(page([detail('STORE_BUSY')], { ready: false }), once), null, 'the page is not up yet');
  assert.equal(retryPlan(page([detail('STORE_BUSY'), { code: 'GUI_BUSY', inDetail: false }]), once), 'all', 'the Connections screen failed too');
  once.acted();
  assert.equal(retryPlan(page([detail('GUI_BUSY')], { view: 'overview' }), once), 'all', 'another tab reads its whole view');
  // The first load failed: start over for a passing reason, stay for any other.
  assert.equal(retryPlan(page([], { fatalCode: 'STORE_BUSY' }), once), 'restart');
  assert.equal(retryPlan(page([detail('TIMEOUT')], { fatalCode: 'INVALID_MODEL' }), once), null);
  assert.equal(retryPlan(page([], { fatalCode: '' }), once), null);
  // The search box's request failed while the server was away (search: the code its retry would answer).
  once.acted();
  assert.equal(retryPlan(page([], { search: 'INTERNAL' }), once), null, 'an error that does not pass by itself is the viewer\'s to retry');
  assert.equal(retryPlan(page([], { search: 'NETWORK' }), once), 'search');
  assert.equal(retryPlan(page([], { search: 'NETWORK' }), once), null, 'and the search is not asked in a loop either');
  once.acted();
  assert.equal(retryPlan(page([], { search: 'NETWORK', ready: false }), once), null);
  assert.equal(retryPlan(page([detail('TIMEOUT')], { search: 'NETWORK' }), once), 'detail', 'failed panes decide what is read; the box is asked with them');
  once.acted();
  assert.equal(retryPlan(page([detail('NOT_FOUND')], { search: 'STORE_BUSY' }), once), 'search');
  assert.equal(retryPlan(page([], { fatalCode: 'INVALID_MODEL', search: 'NETWORK' }), once), null);
  // The return to OK is seen only when the trouble was: a failure that passes by itself has the status read at once.
  assert.deepEqual(['NETWORK', 'TIMEOUT', 'STORE_BUSY', 'GUI_BUSY', 'RECOVERY_REQUIRED'].map(readsStatus), [true, true, true, true, true]);
  assert.deepEqual(['NOT_FOUND', 'INVALID_INPUT', 'INTERNAL_ERROR', 'ABORTED', undefined].map(readsStatus), [false, false, false, false, false]);
});

test('only an error box on screen is a failed pane: one left in a hidden part never reads the view again', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const box = (code) => {
    const el = dom.el('div');
    el.className = 'error';
    if (code !== null) el.dataset.code = code;
    return el;
  };
  const part = (...children) => {
    const el = dom.el('div');
    el.append(...children);
    return el;
  };
  // The Documents tab after a preview failure that has passed: the box of that failure sat on in the
  // hidden .framefail. The status goes Working and back to OK for some other reason.
  const stale = part(box('STORE_BUSY'));
  stale.hidden = true;
  const view = dom.el('main');
  const detail = dom.el('section');
  view.append(detail, stale);
  const once = new RetryOnce();
  const plan = () => retryPlan({ fatalCode: null, view: 'docs', ready: true, failed: failedPanes(view, detail) }, once);
  assert.deepEqual(failedPanes(view, detail), []);
  assert.equal(plan(), null, 'nothing on screen failed: the tab is not read again');
  assert.equal(once.armed, true, 'and the one automatic retry is still there for a real failure');
  // Counting every box in the view, as the page did, reads the tab again once per key or pointer press.
  const counted = view.querySelectorAll('.error[data-code]').map((el) => ({ code: el.dataset.code, inDetail: false }));
  assert.equal(retryPlan({ fatalCode: null, view: 'docs', ready: true, failed: counted }, new RetryOnce()), 'all');
  // The same box on screen is a failed pane.
  stale.hidden = false;
  assert.deepEqual(failedPanes(view, detail), [{ code: 'STORE_BUSY', inDetail: false }]);
  assert.equal(plan(), 'all');
  // Hidden further up (a closed drawer), in the details, and a box that names no code.
  const drawer = part(part(box('NETWORK')));
  drawer.hidden = true;
  detail.append(box('TIMEOUT'));
  view.append(drawer, box(null));
  assert.deepEqual(failedPanes(view, detail), [{ code: 'TIMEOUT', inDetail: true }, { code: 'STORE_BUSY', inDetail: false }]);
  detail.hidden = true;
  assert.deepEqual(failedPanes(view, detail), [{ code: 'STORE_BUSY', inDetail: false }]);
  assert.deepEqual(failedPanes(view, null), [{ code: 'STORE_BUSY', inDetail: false }], 'a page without the details panel');
});

test('the page\'s status monitor reads the failed panes again on every return to OK and marks the body under recovery', async () => {
  const el = () => ({ hidden: true, className: '', textContent: '', title: '', classList: { contains: () => true },
    append() {}, replaceChildren() {} });
  const els = { '#status-badge': el(), '#banner': el(), '#model-changed': el() };
  const ok = { result: { state: 'ok', pending: [], snapshotHash: 'h1' }, gui: {} };
  const answers = [ok, { result: { state: 'busy', pending: [], source: 'gui' }, gui: {} }, ok,
    { result: { state: 'recovery_required', pending: [] }, gui: { commands: [] } }, ok];
  globalThis.document = { hidden: false, addEventListener() {}, querySelector: (selector) => els[selector] || null,
    createElement: () => ({ append() {}, setAttribute() {}, addEventListener() {} }), createTextNode: (text) => text };
  globalThis.Node = class {};
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => answers.shift() });
  try {
    const marks = [];
    let retried = 0;
    const monitor = pageStatus({ toast() {}, body: { classList: { toggle: (name, on) => marks.push([name, on]) } }, retry: () => { retried += 1; } });
    await monitor.poll();
    await monitor.poll();
    assert.equal(retried, 0);
    await monitor.poll();
    assert.equal(retried, 1, 'busy -> ok');
    await monitor.poll();
    assert.deepEqual(marks, [['recovery', true]]);
    await monitor.poll();
    assert.deepEqual([retried, marks], [2, [['recovery', true], ['recovery', false]]], 'recovery -> ok');
  } finally {
    delete globalThis.document;
    delete globalThis.Node;
    delete globalThis.fetch;
  }
});

test('the search box hears of every Node the details really opened, and of a listed Node that is gone', () => {
  const calls = [];
  const search = { remember: (node) => calls.push(['remember', node.id]), forget: (id) => calls.push(['forget', id]) };
  const node = { id: 'n1', key: 'FEAT-001', title: 'Title', layer: 'L2', type: 'feature' };
  reportOpened(search, { nodeId: 'n1', payload: { result: { node } }, error: null }, 'n1');
  assert.deepEqual(calls, [['remember', 'n1']]);
  // The read of n2 failed: the panel still holds n1's answer and says why n2 could not be read.
  reportOpened(search, { nodeId: 'n2', payload: { result: { node } }, error: { code: 'NOT_FOUND' } }, 'n2');
  assert.deepEqual(calls[1], ['forget', 'n2'], 'a Node the model no longer has is not offered again');
  reportOpened(search, { nodeId: 'n3', payload: { result: { node } }, error: { code: 'STORE_BUSY' } }, 'n3');
  reportOpened(search, { nodeId: 'n4', payload: { result: { broken: true, record: {} } }, error: null }, 'n4');
  reportOpened(search, { nodeId: 'n9', payload: { result: { node } }, error: null }, 'n1'); // the viewer has moved on to n9
  reportOpened(search, { nodeId: 'n1', payload: null, error: null }, 'n1');
  assert.equal(calls.length, 2, 'a busy read, a broken record and an overtaken pick change nothing');
  reportOpened(null, { nodeId: 'n1', payload: { result: { node } } }, 'n1'); // before the box exists
});

test('a search pick opens on the Connections screen and hands the focus to what it opened', async () => {
  const run = async ({ selectedAfter = 'n1', pane = { focused: 0, focus() { this.focused += 1; } }, searchingAfter = false }) => {
    const steps = [];
    const state = { selected: null };
    let searching = false;
    await openSearchPick({ id: 'n1' }, 'code', { state,
      select: async (id, options) => { steps.push(['select', id, options.tab]); state.selected = selectedAfter; searching = searchingAfter; },
      pane: (tab) => { steps.push(['pane', tab]); return pane; },
      searching: () => searching });
    return { steps, focused: pane ? pane.focused : null };
  };
  assert.deepEqual(await run({}), { steps: [['select', 'n1', 'code'], ['pane', 'code']], focused: 1 }, 'the page says which pane a pick of that tab gives the keyboard to');
  assert.equal((await run({ selectedAfter: 'n2' })).focused, 0, 'the viewer picked another Node while this one was read');
  assert.equal((await run({ searchingAfter: true })).focused, 0, 'the viewer went on in the search box while it was read: the focus stays there');
  assert.equal((await run({ pane: null })).focused, null, 'no details pane (the read failed): nothing to focus');
  // A Node row, a section's Node and the Node an Edge starts from: the tab they ask for, and the entry
  // `search`. No pick names a file, a ChangeSet or a document: they open their own screens (openSearchAddress).
  const asked = [];
  const page = { state: { selected: null }, select: async (id, options) => { asked.push(options); }, pane: () => null };
  await openSearchPick({ id: 'n1' }, undefined, page);
  await openSearchPick({ id: 'n1' }, 'source', page);
  assert.deepEqual(asked, [{ tab: undefined, entry: 'search' }, { tab: 'source', entry: 'search' }],
    'a pick is the entry `search`: the page opens it with the lens of that entry (defaultLens)');
});

test('a file, a ChangeSet or a section\'s document chosen in the search box opens its screen at its own address, and its heading takes the focus unless the viewer went on in the box', () => {
  const run = (hash, { searching = false, pane = true } = {}) => {
    const steps = [];
    openSearchAddress(hash, { open: (address) => steps.push(address), pane: () => (pane ? { focus: () => steps.push('focus') } : null), searching: () => searching });
    return steps;
  };
  assert.deepEqual(run(fileAddress('a_cart_api')), ['#focus/file/a_cart_api', 'focus'], 'the address of the file\'s screen, then its heading');
  assert.deepEqual(run(otherAddress('change', 'chg_1')), ['#focus/change/chg_1', 'focus'], 'a ChangeSet\'s screen');
  assert.deepEqual(run(otherAddress('doc', 'f_1')), ['#focus/doc/f_1', 'focus'], 'a document\'s screen');
  assert.deepEqual(run(fileAddress('a_cart_api'), { searching: true }), ['#focus/file/a_cart_api'], 'the viewer went on in the box: the focus stays there');
  assert.deepEqual(run(fileAddress('a_cart_api'), { pane: false }), ['#focus/file/a_cart_api'], 'no heading: nothing to focus');
});

test('a steps load that ends on another tab leaves that tab\'s address alone', () => {
  const screen = (route = '') => {
    const opened = [];
    return { list: {}, route, opened, openRoute: (parts, options) => opened.push([parts, options]) };
  };
  // /api/steps answered after the viewer went on: the address names a Node of the flow map or of the
  // overview drawer (it may even be a lane, as a workflow Node is), never a steps route.
  for (const [view, hash] of [['focus', '#focus/node/n_4235'], ['focus', '#flow'], ['overview', '#overview/n_lane'], ['docs', '#docs'],
    ['focus', '#steps/n_lane'], ['steps', '#flow/n_lane'], ['steps', '#stepsx/n_lane'], ['steps', '']]) {
    const steps = screen();
    assert.equal(readStepsAddress(steps, view, hash), false, `${view} ${hash}`);
    assert.deepEqual(steps.opened, [], `${view} ${hash}`);
  }
  // Still on the steps tab: the lane, child and step of the address open, without a new history entry.
  const steps = screen();
  assert.equal(readStepsAddress(steps, 'steps', '#steps/n_lane/n_child/3'), true);
  assert.deepEqual(steps.opened, [[['n_lane', 'n_child', '3'], { push: false, scroll: true }]]);
  // What is shown already is not opened again (a replay would restart), and a bare #steps with nothing picked is at rest.
  const shown = screen('n_lane/2');
  assert.equal(readStepsAddress(shown, 'steps', '#steps/n_lane/2'), false);
  assert.equal(readStepsAddress(screen(), 'steps', '#steps'), false);
  assert.equal(readStepsAddress(shown, 'steps', '#steps'), true, 'Back to the bare address clears the pick');
  assert.deepEqual(shown.opened, [[[], { push: false, scroll: true }]]);
  // Before the screen exists or has lanes there is nothing to open.
  assert.equal(readStepsAddress(null, 'steps', '#steps/n_lane'), false);
  const empty = { ...screen(), list: null };
  assert.equal(readStepsAddress(empty, 'steps', '#steps/n_lane'), false);
  assert.deepEqual(empty.opened, []);
});

test('a #review address is opened only while the Review tab is the open one, and only when it names something else than what is shown', () => {
  const screen = (route = '') => {
    const opened = [];
    return { route, opened, openRoute: (parts, options) => opened.push([parts, options]) };
  };
  // The viewer is on another tab (or the address is another tab's): nothing is read from here.
  for (const [view, hash] of [['focus', '#review/pair/L2-L1'], ['overview', '#review'], ['steps', '#review/node/n_abc'], ['docs', '#review/view/rejected'],
    ['review', '#flow/n_abc'], ['review', '#steps/n_lane'], ['review', '#reviewer/pair/L2-L1'], ['review', '#overview'], ['review', '']]) {
    const review = screen();
    assert.equal(readReviewAddress(review, view, hash), false, `${view} ${hash}`);
    assert.deepEqual(review.opened, [], `${view} ${hash}`);
  }
  // On the Review tab: what the address names opens, without a new history entry.
  for (const [hash, parts] of [['#review/pair/L2-L1', ['pair', 'L2-L1']], ['#review/pair/L2-L1/depends_on', ['pair', 'L2-L1', 'depends_on']],
    ['#review/node/n_abc', ['node', 'n_abc']], ['#review/view/rejected', ['view', 'rejected']]]) {
    const review = screen();
    assert.equal(readReviewAddress(review, 'review', hash), true, hash);
    assert.deepEqual(review.opened, [[parts, { push: false }]], hash);
  }
  // What is shown already is not opened again: its rows, its selection and its page stay.
  assert.equal(readReviewAddress(screen(''), 'review', '#review'), false);
  assert.equal(readReviewAddress(screen(''), 'review', '#review/'), false);
  assert.equal(readReviewAddress(screen('pair/L2-L1/depends_on'), 'review', '#review/pair/L2-L1/depends_on'), false);
  assert.equal(readReviewAddress(screen('node/n_abc'), 'review', '#review/node/n_abc'), false);
  const lane = screen('pair/L2-L1/depends_on');
  assert.equal(readReviewAddress(lane, 'review', '#review'), true, 'Back to the bare address shows the first lane again');
  assert.deepEqual(lane.opened, [[[], { push: false }]]);
  // An address that is no address of the tab goes to the screen too, which corrects it and says so,
  // also when the nearest thing it can show is what is shown already.
  for (const hash of ['#review/pair/L9-L1', '#review/lane/3', '#review/node/x', '#review/view/queue']) {
    const review = screen('');
    assert.equal(readReviewAddress(review, 'review', hash), true, hash);
    assert.deepEqual(review.opened, [[hash.split('/').slice(1), { push: false }]], hash);
  }
  const pair = screen('pair/L2-L1');
  assert.equal(readReviewAddress(pair, 'review', '#review/pair/L2-L1/likes'), true, 'the type is not one: the pair is shown, and the address must say so');
  // Before the screen exists there is nothing to open.
  assert.equal(readReviewAddress(null, 'review', '#review/pair/L2-L1'), false);
  assert.equal(readReviewAddress(undefined, 'review', '#review'), false);
});

test('a pane that failed for a passing reason has the status read at once; any other failure leaves the poll alone', () => {
  const status = { polls: 0, poll() { status.polls += 1; } };
  for (const code of ['STORE_BUSY', 'GUI_BUSY', 'RECOVERY_REQUIRED', 'NETWORK', 'TIMEOUT']) paneFailed({ code }, status);
  assert.equal(status.polls, 5);
  for (const code of ['NOT_FOUND', 'INVALID_INPUT', 'INTERNAL_ERROR', 'BROKEN_RECORD', undefined]) paneFailed({ code }, status);
  assert.equal(status.polls, 5);
  assert.doesNotThrow(() => paneFailed({ code: 'STORE_BUSY' }, null), 'a failure before the status monitor exists');
});

test('the tab of the open view is marked and brought into sight; the others are neither', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const [flow, review] = [dom.el('button'), dom.el('button')];
  flow.classList.add('on');
  markTab(flow, false);
  markTab(review, true);
  assert.deepEqual([flow.classList.contains('on'), flow.getAttribute('aria-current'), flow.scrolledTo], [false, 'false', undefined]);
  assert.deepEqual([review.classList.contains('on'), review.getAttribute('aria-current'), review.scrolledTo], [true, 'page', 1],
    'a narrow tab bar scrolls sideways: the tab that is open is not left outside it');
});

test('the language select keeps the keyboard over the page load that changes the language, once, and only when it had it', () => {
  const tab = new Map(); // the tab's own storage: it lives as long as the tab, over a page load
  const storage = () => ({ getItem: (key) => (tab.has(key) ? tab.get(key) : null), setItem: (key, value) => tab.set(key, String(value)), removeItem: (key) => tab.delete(key) });
  const load = () => { // one page load: the select of that page, and what was asked of it
    const doc = { activeElement: null };
    const select = { value: 'en', focused: 0, heard: [], focus() { this.focused += 1; doc.activeElement = this; },
      addEventListener(type, listener) { this.heard.push([type, listener]); } };
    const set = [];
    languageSelect(select, { setLanguage: (lang) => set.push(lang), storage, doc });
    const change = (value) => { select.value = value; for (const [type, listener] of select.heard) if (type === 'change') listener(); };
    return { doc, select, set, change };
  };
  let page = load();
  assert.equal(page.select.focused, 0, 'a first load leaves the keyboard where the browser puts it');
  page.doc.activeElement = page.select; // the viewer tabbed to the select and picked a language with the arrow keys
  page.change('ko');
  assert.deepEqual([page.set, tab.get(LANG_FOCUS)], [['ko'], '1'], 'the language is set (which loads the page anew) after the tab remembered where the keyboard was');
  page = load();
  assert.equal(page.select.focused, 1, 'the page that loads next gives the keyboard back to the select');
  assert.equal(tab.has(LANG_FOCUS), false);
  assert.equal(load().select.focused, 0, 'once: a later load by hand does not move the keyboard');

  page = load();
  page.doc.activeElement = { name: 'something else' }; // changed without the keyboard on it (a script, an extension)
  page.change('en');
  assert.deepEqual([page.set, tab.has(LANG_FOCUS)], [['en'], false]);
  assert.equal(load().select.focused, 0);

  // A browser that blocks the tab's storage: the language still changes, and nothing else happens.
  const blocked = () => { throw new Error('storage is blocked'); };
  const doc = { activeElement: null };
  const select = { value: 'ko', focused: 0, heard: [], focus() { this.focused += 1; }, addEventListener(type, listener) { this.heard.push(listener); } };
  const set = [];
  languageSelect(select, { setLanguage: (lang) => set.push(lang), storage: blocked, doc });
  doc.activeElement = select;
  select.heard[0]();
  assert.deepEqual([set, select.focused], [['ko'], 0]);
});

test('a control that hides when its action is done hands the keyboard to the view heading', async () => {
  const page = () => {
    const body = { name: 'body' };
    const doc = { body, activeElement: null };
    const heading = { focused: [], focus(options) { this.focused.push(options); doc.activeElement = this; } };
    const control = { hidden: false };
    return { doc, body, heading, control };
  };
  // Enter on "The model changed - reload": the reload hides the button and the browser drops the focus to the body.
  let p = page();
  p.doc.activeElement = p.control;
  await keepFocus(p.control, async () => { p.control.hidden = true; p.doc.activeElement = p.body; }, p.heading, p.doc);
  assert.deepEqual(p.heading.focused, [{ preventScroll: true }]);
  // Some browsers leave the hidden button as the active element: the same.
  p = page();
  p.doc.activeElement = p.control;
  await keepFocus(p.control, async () => { p.control.hidden = true; }, p.heading, p.doc);
  assert.equal(p.heading.focused.length, 1);
  // The reload failed: the button is still there and keeps the focus; the error goes to the caller.
  p = page();
  p.doc.activeElement = p.control;
  await assert.rejects(keepFocus(p.control, async () => { throw new Error('STORE_BUSY'); }, p.heading, p.doc), /STORE_BUSY/);
  assert.deepEqual([p.heading.focused, p.doc.activeElement === p.control], [[], true]);
  // The focus was somewhere else (a pointer on some browsers), or the viewer moved on meanwhile: it is left alone.
  p = page();
  const elsewhere = { name: 'list' };
  p.doc.activeElement = elsewhere;
  await keepFocus(p.control, async () => { p.control.hidden = true; }, p.heading, p.doc);
  assert.deepEqual(p.heading.focused, []);
  p = page();
  p.doc.activeElement = p.control;
  await keepFocus(p.control, async () => { p.control.hidden = true; p.doc.activeElement = elsewhere; }, p.heading, p.doc);
  assert.deepEqual(p.heading.focused, []);
  p = page(); // a pointer click in a browser that does not focus buttons: the body had the focus and keeps it
  p.doc.activeElement = p.body;
  await keepFocus(p.control, async () => { p.control.hidden = true; }, p.heading, p.doc);
  assert.deepEqual(p.heading.focused, []);
  // An older index.html has no heading: nothing to do, nothing thrown.
  p = page();
  p.doc.activeElement = p.control;
  await keepFocus(p.control, async () => { p.control.hidden = true; }, null, p.doc);
});

test('the number on the Review tab is read again when the status is back, once per action of the viewer, if it failed for a passing reason behind another tab', () => {
  const once = new RetryOnce();
  assert.equal(badgeRetry({ view: 'focus', failure: 'NETWORK' }, once), true);
  assert.equal(badgeRetry({ view: 'focus', failure: 'NETWORK' }, once), false, 'one retry: a number that fails again waits for the viewer');
  once.acted();
  assert.equal(badgeRetry({ view: 'overview', failure: 'GUI_BUSY' }, once), true);
  once.acted();
  assert.equal(badgeRetry({ view: 'focus', failure: null }, once), false, 'nothing failed');
  assert.equal(badgeRetry({ view: 'focus', failure: 'INTERNAL_ERROR' }, once), false, 'a failure that does not pass by itself is not asked for again by the status');
  assert.equal(badgeRetry({ view: 'review', failure: 'NETWORK' }, once), false, 'the open Review tab shows the failure in its lanes, which retryPlan reads');
  assert.equal(once.take(), true, 'a retry that was not due is not used up');
});

test('the number on the Review tab waits for what the landing tab draws first: the first tab\'s centre, the first list on Review', async () => {
  const order = [];
  let centreHere;
  let listHere;
  const flow = () => { order.push('first'); return new Promise((resolve) => { centreHere = resolve; }); };
  const review = { listed: new Promise((resolve) => { listHere = resolve; }) };
  const tick = () => new Promise((resolve) => { setTimeout(resolve, 0); });
  firstDrawn('focus', flow, review).then(() => order.push('after the centre'));
  firstDrawn('review', flow, review).then(() => order.push('after the first list'));
  for (const view of ['overview', 'steps', 'docs']) firstDrawn(view, flow, review).then(() => order.push(view));
  await tick();
  assert.deepEqual(order, ['first', 'overview', 'steps', 'docs'], 'the other tabs draw nothing that waits behind it; what the first tab draws first is asked of it on that tab alone');
  listHere();
  await tick();
  assert.deepEqual(order.slice(4), ['after the first list']);
  centreHere();
  await tick();
  assert.deepEqual(order.slice(5), ['after the centre']);
});

test('app.mjs hands the page\'s own parts to each of these rules', () => {
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const part = (from, to) => app.slice(app.indexOf(from), app.indexOf(to, app.indexOf(from)));
  const has = (text, piece, why) => assert.ok(text.includes(piece), why || piece);

  const load = part('async function loadProject()', '\n}\n');
  has(load, 'state.project = projectFacts(payload, LANG);', 'every tab reads the facts from state.project');
  has(load, 'search.useProject(r.projectRoot);', 'the recent Nodes are read for this project');
  has(part('async function start()', '\n}\n'), 'docs = new DocsScreen($(\'#view-docs\'), { project: state.project, toast });');

  // A number of the Overview opens its list by the one function a number of Home uses: the page keeps no
  // set of IDs for it, and no other opener of a list exists.
  assert.doesNotMatch(app, /openFilter|listRequest|applyListRequest/, 'the list request of the left list is gone');
  const overviewPart = part('overview = new OverviewScreen(', '\n  });\n');
  has(overviewPart, 'openList,', 'the Overview is handed openList');
  assert.equal(app.split('find.open(').length, 2, 'a list is opened in one place');
  has(part('function openList(query)', '\n}\n'), 'find.open(query);');

  const start = part('async function start()', '\n}\n');
  has(start, 'status = pageStatus({ toast, body: document.body, retry: retryFailed });');
  has(start, 'for (const type of [\'pointerdown\', \'keydown\']) document.addEventListener(type, () => { retryOnce.acted(); badgeOnce.acted(); }, true);',
    'a key or a pointer press anywhere allows the next automatic retry, of the panes and of the number on the Review tab');
  // What the page itself asks of the server: the project's facts, and nothing of the model besides. Every
  // other request is a screen's own, made when that screen is shown (first-load.test.mjs).
  assert.deepEqual([...app.matchAll(/\bapi\('([^']+)'/g)].map((found) => found[1]), ['/api/project']);
  assert.doesNotMatch(app, /loadBulk|onBulk|loadGraph|renderList/, 'no read of every Node and no read of /api/bulk is left in the page');
  assert.ok(start.indexOf('search = setupSearch();') < start.indexOf('await loadProject();'), 'the box exists before the project names its recents');

  has(part('function showError(error)', '\n}\n'), 'if (readsStatus(error.code) && status) status.poll();', 'a passing failure has the status read now');

  const retry = part('function retryFailed()', '\n}\n');
  has(retry, 'const plan = retryPlan({');
  has(retry, '}, retryOnce);');
  has(retry, 'failed: fatal.hidden ? failedPanes($(`#view-${state.view}`), $(\'#detail\')) : [],', 'the failed panes are the boxes on screen');
  assert.doesNotMatch(retry, /querySelectorAll|\$\$\(/, 'no other count of error boxes');
  for (const [plan, act] of [['restart', 'location.reload()'], ['all', 'reloadAll().catch(showError)']]) {
    assert.match(retry, new RegExp(`plan === '${plan}'\\) ${act.replace(/[().]/g, '\\$&')};`), plan);
  }
  has(retry, 'else if (plan === \'detail\' && state.selected) showDetail(state.selected);');
  has(retry, 'else if (plan === \'detail\' && state.selectedPath) detail.showBroken(state.selectedPath);');
  assert.doesNotMatch(retry, /PASSING_CODES|\.filter\(/, 'what is read again is decided by retryPlan alone');

  has(retry, 'search: search ? search.failure : null }, retryOnce);', 'the search box\'s failed request is part of the same plan');
  has(retry, 'if (plan === \'search\' || plan === \'detail\') search.retry();');
  has(retry, 'if (plan !== \'restart\' && plan !== \'all\' && review && badgeRetry({ view: state.view, failure: review.countFailure }, badgeOnce)) review.recount();',
    'the number on the Review tab is read again by badgeRetry\'s word alone, when the plan does not read everything anyway');
  has(part('function setView(view, { push = true, center = \'focus\' } = {})', '\n}\n'), 'if (view !== \'review\' && review) review.recount();',
    'opening another tab asks once more for a number that failed');

  // The snapshot the page stands on, and the two counts in the bar of the first tab, come with the project's facts.
  for (const piece of ['status.setLoaded(r.snapshotHash);', '$(\'#hash\').textContent = short(r.snapshotHash);', 'showNodeCount($(\'#node-count\'), S.nodes, r.counts.nodes, S.countTitle);',
    '$(\'#edge-count\').textContent = ` · ${S.edges} ${r.counts.edges}`;', 'button.hidden = !broken;', 'button.textContent = broken ? S.broken.count(broken) : \'\';']) has(load, piece);
  // The Node count is the way to the list of every Node, and the count of broken records the way to theirs:
  // each opens the list a number of Home opens, by the one opener of a list.
  has(start, "$('#node-count').addEventListener('click', () => openList({ kind: 'nodes' }));");
  has(start, "$('#broken-count').addEventListener('click', openBroken);");
  assert.deepEqual(part('function openBroken()', '\n}\n').split('\n').slice(1).map((line) => line.trim()), ["openList({ kind: 'broken' });"]);
  assert.deepEqual(part('function openBrokenPath(path)', '\n}\n').split('\n').slice(1).map((line) => line.trim()), ['openBroken();', 'return showBrokenRecord(path);'],
    'a broken record without a Node, picked on the Overview: the list of broken records, and its file in the details');
  has(overviewPart, 'openBroken,\n    openBrokenPath,');
  has(part("async function selectNode(nodeId, { tab, write = 'push', entry = 'link' } = {})", '\n}\n'), 'await showDetail(nodeId, tab, { opened: true });');
  // The file a Node was opened from (a row of a file's screen) reaches the details panel with that one opening and no other.
  has(part('async function showDetail(nodeId, tab, { opened = false, file } = {})', '\n}\n'), 'await detail.show(nodeId, tab, undefined, { file });');
  assert.deepEqual(app.split('\n').filter((line) => /(showDetail|detail\.show)\(/.test(line) && /\bfile\b/.test(line.split('//')[0]) && !line.startsWith('async function')).map((line) => line.trim()),
    ['showDetail(nodeId, tab, { opened: true, file });', 'await detail.show(nodeId, tab, undefined, { file });'], 'no other opening names a file');
  // Nothing in either function touches the file on its way: their bodies are these lines and no others.
  const lines = (text) => text.split('\n').slice(1).map((line) => line.trim());
  assert.deepEqual(lines(part('async function showDetail(nodeId, tab, { opened = false, file } = {})', '\n}\n')),
    ['if (!nodeId) return detail.empty();', 'await detail.show(nodeId, tab, undefined, { file });', 'if (opened) rememberOpened(nodeId, detail);']);
  assert.deepEqual(lines(part("async function selectNode(nodeId, { tab, write = 'push', entry = 'link' } = {})", '\n}\n')),
    ["if (state.view !== 'focus' || state.center !== 'focus') setView('focus', { push: false });", 'setShown(nodeId);',
      'focus.start({ id: nodeId }, { write, entry });', "setMobileTab(tab ? 'detail' : 'center');", 'await showDetail(nodeId, tab, { opened: true });'],
    'a Node is known by its ID alone until its answer is here: nothing beside the screen holds its label');

  has(part('function rememberOpened(nodeId, panel)', '\n}\n'), 'reportOpened(search, panel, nodeId);');
  has(app, 'if (opened) rememberOpened(nodeId, detail);', 'the first tab\'s details report what they opened');
  has(app, 'onOpened: (id) => rememberOpened(id, overview.detail),', 'and so does the overview drawer');

  const pick = part('function setupSearch()', '\n}\n');
  has(pick, 'openNode: (node, { tab } = {}) => openSearchPick(node, tab, {');
  has(pick, "const screen = (hash) => openSearchAddress(hash, { open: openAddress, pane: () => $('#focus-screen [data-act=title]'), searching: () => search.inUse });",
    'a file, a ChangeSet and a document of the box open their screens by their addresses');
  for (const piece of ['openFile: (id) => screen(fileAddress(id)),', "openChange: (id) => screen(otherAddress('change', id)),",
    "openDocument: (id) => screen(otherAddress('doc', id)),"]) has(pick, piece);
  for (const piece of ['state,', 'select: selectNode,',
    'pane: (asked) => (asked ? $(\'#detail [role=tabpanel]\') : $(\'#focus-screen [data-act=title]\')),', 'searching: () => search.inUse,',
    'onRecent: () => { if (focus) focus.recentChanged(); },']) has(pick, piece);

  has(part('function setView(view, { push = true, center = \'focus\' } = {})', '\n}\n'), 'if (view === \'steps\') steps.show().then(() => readStepsHash());');
  has(part('function readStepsHash()', '\n}\n'), 'readStepsAddress(steps, state.view, location.hash);', 'the view and the address of the moment the load ends');
  assert.doesNotMatch(app, /steps\.openRoute\(/, 'the steps address is opened by readStepsAddress alone');

  // The Review tab: it is a tab like the others, gets the page's own facts, and its address is read by one rule.
  has(app, "const VIEWS = TABS; // 'focus' (Connections) first");
  assert.deepEqual(TABS, ['focus', 'overview', 'structure', 'steps', 'docs', 'review']);
  for (const piece of ["review = new ReviewScreen($('#view-review'), {", "tab: $('#nav-review'),", 'project: () => state.project,',
    "isOpen: () => state.view === 'review',", 'openNode: (id) => openNode(id),', 'onFailure: (error) => paneFailed(error, status),',
    'onWrite: () => { home.reload(); find.reload(); },']) has(start, piece);
  const chosen = part('function setView(view, { push = true, center = \'focus\' } = {})', '\n}\n');
  has(chosen, "if (view === 'review' && !readReviewHash()) review.show();", 'an address that names something opens that; otherwise the tab shows what it has');
  has(chosen, 'if (push) writeTabEntry(view, { center: state.center, focus, find, overview, structure, steps, review }, nav);',
    'the tab button writes the address of what the tab shows, by the one rule');
  assert.doesNotMatch(chosen, /pushState|location\.hash/, 'and by nothing else');
  has(chosen, 'markTab($(`#nav-${name}`), name === view);', 'every tab is marked by the one rule, which keeps the open one in sight');
  has(part('function readReviewHash()', '\n}\n'), 'return readReviewAddress(review, state.view, location.hash);');
  has(part('function readHash()', '\n}\n'), "if (to.view === 'docs' || to.view === 'review') return setView(to.view, { push: false });");
  assert.doesNotMatch(app, /review\.openRoute\(|review\.pick\(|review\.setScope\(/, 'the review address is opened by readReviewAddress alone');
  const again = part('async function reloadAll()', '\n}\n');
  has(again, 'review.reload();', '"model changed" and the retry after a failure read the queue again; the draft stays');
  assert.ok(again.indexOf('await loadProject();') < again.indexOf('review.reload();'), 'after the project facts, which name the draft');
  has(start, 'firstDrawn(state.view, () => firstOfCenter(state.center, { focus, home, find }), review)'
    + '.finally(() => { review.count(); });', 'the number on the Review tab is asked for once the landing tab has its data, and nothing else is');
  assert.ok(start.indexOf('await loadProject();') < start.indexOf('review = new ReviewScreen('), 'the screen reads the draft of the project it is made for');

  has(start, '$(\'#model-changed\').addEventListener(\'click\', (event) => keepFocus(event.currentTarget, reloadAll, $(\'#view-title\')).catch(showError));');
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  assert.match(html, /<h2 class="sr-only" id="view-title" tabindex="-1"/, 'the heading can take the focus');
  // The list of every Node that stood beside the screen is gone from the page, with all that only served it.
  assert.doesNotMatch(html, /id="(panel-left|node-list|list-count|count|list-by|list-by-note|f-layer|f-type|f-lifecycle|id-filter|id-filter-label|id-filter-clear|split-left|toggle-left)"/);
  assert.match(html, /<p class="modelcount" id="model-count"><button type="button" class="link" id="node-count" data-s-attr="title:countTitle"><\/button><span id="edge-count"><\/span><button type="button" class="link brokencount" id="broken-count" data-s-attr="title:broken\.countTitle" hidden><\/button><\/p>/,
    'the two counts are buttons of the first tab\'s bar; the broken count shows only when there is one');

  has(part('function applyStrings()', '\n}\n'), 'languageSelect(select, { setLanguage, storage: () => sessionStorage });', 'the language select is wired by the one rule');
  assert.doesNotMatch(app, /select\.addEventListener\('change'/, 'and by nothing else');

  const reload = part('async function reloadAll()', '\n}\n');
  has(reload, 'search.invalidate();', 'a refresh asks the search rows again');
  has(reload, 'dropBulk();', 'and drops the kept /api/bulk answer without asking for another: the Overview asks when it is drawn next');
  assert.ok(reload.indexOf('await loadProject();') < reload.indexOf('dropBulk();'));
});

test('an address names a tab, the Connections screen or a list; a page without one lands where the server says', () => {
  assert.deepEqual(addressOf(''), { view: 'focus', center: 'focus', parts: [] }, 'no address: the Connections tab\'s start');
  assert.deepEqual(addressOf('#focus'), { view: 'focus', center: 'focus', parts: [] });
  assert.deepEqual(addressOf('#focus/node/n_abc'), { view: 'focus', center: 'focus', parts: ['node', 'n_abc'] });
  assert.deepEqual(addressOf('#focus/file/a_x'), { view: 'focus', center: 'focus', parts: ['file', 'a_x'] });
  for (const [hash, view, parts] of [['#overview', 'overview', []], ['#overview/n_abc', 'overview', ['n_abc']], ['#steps/n_lane/2', 'steps', ['n_lane', '2']], ['#docs', 'docs', []],
    ['#review/node/n_abc', 'review', ['node', 'n_abc']]]) assert.deepEqual(addressOf(hash), { view, parts }, hash);
  for (const hash of ['#nothing', '#focused/node/n_abc', '#Flow', '#/focus', '#flows', '#explorer/n_abc']) assert.deepEqual(addressOf(hash), { view: 'focus', center: 'focus', parts: [] }, hash);
  // The landing value of the server (the page's inspan-landing meta) decides the first screen; an address wins.
  assert.equal(landingAddress('', 'overview'), '#overview', 'a server started with a ledger lands on the overview');
  assert.equal(landingAddress('', 'focus'), null, 'otherwise on the Connections tab, which is where a page without an address is');
  assert.equal(landingAddress('', null), null, 'an older page without the value');
  assert.equal(landingAddress('#focus/node/n_abc', 'overview'), null);
  assert.equal(landingAddress('#flow', 'overview'), null, 'an address of the map that is gone is an address: it wins too');
  assert.equal(landingAddress('', 'something-else'), null);
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const start = app.slice(app.indexOf('async function start()'));
  assert.ok(start.includes("const landed = landingAddress(location.hash, landing ? landing.content : null);\n  if (landed) history.replaceState(null, '', landed);\n  readHash();"),
    'the page writes the landing address before it reads where it is');
  const read = app.slice(app.indexOf('function readHash()'), app.indexOf('\n}\n', app.indexOf('function readHash()')));
  assert.ok(read.includes('const to = addressOf(location.hash);') && read.includes("setView('focus', { push: false });") && read.includes('showFocusRoute(to.parts);'));
});

// The map of the whole model is gone. Its addresses lead to what they named, by the ID alone.
const NODE = 'n_e0265e72785a5c4f9b363b50e6d8be73';
const FILE = 'a_3b9511e600645e2fa2167507c9015786';

test('an address of the map that is gone leads to what it named: nothing, a Node, a file, or something that is neither', () => {
  // 1. No ID (#flow, #explore): the start of the Connections tab, which is Home.
  assert.equal(movedAddress(null), '#focus');
  assert.equal(movedAddress(''), '#focus');
  assert.equal(movedAddress(undefined), '#focus');
  // 2. The ID of a Node: that Node on the Connections screen, at the address the screen itself writes.
  assert.equal(movedAddress(NODE), `#focus/node/${NODE}`);
  assert.equal(movedAddress(NODE), focusAddress(NODE), 'the address is the screen\'s own');
  // 3. The ID of a file (an Artifact ID starts with a_): the file's screen, at the address it writes itself.
  assert.equal(movedAddress(FILE), `#focus/file/${FILE}`);
  assert.equal(movedAddress(FILE), fileAddress(FILE));
  assert.deepEqual(parseFocusRoute(['file', FILE]), { kind: 'file', id: FILE });
  assert.equal(isFileId(FILE), true);
  assert.equal(isFileId(NODE), false);
  assert.equal(isFileId(undefined), false);
  // 4. Anything else is taken for a Node, and the Connections screen says what it says to such an address today:
  // an ID the model does not have is asked for and answered "no such Node", a text that is no ID is asked for nowhere.
  assert.equal(movedAddress('n_00000000000000000000000000000000'), '#focus/node/n_00000000000000000000000000000000');
  assert.deepEqual(parseFocusRoute(['node', 'n_00000000000000000000000000000000']), { kind: 'node', id: 'n_00000000000000000000000000000000', lens: 'connections' });
  assert.equal(movedAddress('not%20an%20id!'), '#focus/node/not%20an%20id!');
  assert.deepEqual(parseFocusRoute(['node', 'not%20an%20id!']), { kind: 'unshowable' }, 'no request is made for it');
  assert.equal(movedAddress('A_upper'), '#focus/node/A_upper', 'only a_ in lower case names a file, as the server writes it');
  assert.equal(movedAddress('ab_cart'), '#focus/node/ab_cart', 'an a alone does not make a file: the ID starts with a_');

  // The address rule of the page gives the place of the new address, and the address to put in the old one's entry.
  const focusAt = (parts) => ({ view: 'focus', center: 'focus', parts });
  for (const old of ['flow', 'explore']) {
    assert.deepEqual(addressOf(`#${old}`), { ...focusAt([]), rewrite: '#focus' }, `#${old}`);
    assert.deepEqual(addressOf(`#${old}/`), { ...focusAt([]), rewrite: '#focus' }, `#${old}/`);
    assert.deepEqual(addressOf(`#${old}/${NODE}`), { ...focusAt(['node', NODE]), rewrite: `#focus/node/${NODE}` });
    assert.deepEqual(addressOf(`#${old}/${FILE}`), { ...focusAt(['file', FILE]), rewrite: `#focus/file/${FILE}` });
    assert.deepEqual(addressOf(`#${old}/x`), { ...focusAt(['node', 'x']), rewrite: '#focus/node/x' });
    assert.deepEqual(addressOf(`#${old}/${NODE}/more`), { ...focusAt(['node', NODE]), rewrite: `#focus/node/${NODE}` }, 'the first part after the name was the ID, as it was for the map');
  }
  for (const hash of ['#focus', `#focus/node/${NODE}`, `#focus/file/${FILE}`, '#find/nodes', '#overview', '#steps', '#docs', '#review']) {
    assert.equal(addressOf(hash).rewrite, undefined, `${hash} is no address of the map: nothing is rewritten`);
  }
  // No tab is named flow or explore, and no tab's button writes such an address any more.
  assert.deepEqual(TABS.filter((name) => name === 'flow' || name === 'explore'), []);

  // The page replaces the address in the entry there is and never adds one, so that Back does not
  // return to the old address and bounce forward again. It does so in one place, before anything is shown.
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  const lines = fn('readHash').split('\n').map((line) => line.trim());
  assert.deepEqual(lines.slice(1, 3), ['const to = addressOf(location.hash);', "if (to.rewrite) history.replaceState(null, '', to.rewrite);"]);
  assert.equal(app.split('to.rewrite').length, 3, 'the rewrite is read there and nowhere else');
  assert.doesNotMatch(app, /['`]#(flow|explore)/, 'the page itself writes no address of the map');
  for (const name of ['app.mjs', 'wiring.mjs', 'focus.mjs', 'find.mjs', 'detail.mjs', 'overview.mjs', 'steps.mjs', 'review.mjs', 'docs.mjs', 'search.mjs', 'index.html']) {
    const code = readFileSync(new URL(`../${name}`, import.meta.url), 'utf8').split('\n').map((line) => line.replace(/(^|\s)\/\/.*$/, '')).join('\n');
    assert.doesNotMatch(code, /['"`]#(flow|explore)\b|href="#(flow|explore)/, `${name} holds no link to an address of the map`);
  }
});

test('a file\'s address is read as any address of the Connections screen: the stand-in that served until file Focus is gone', () => {
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const wiring = readFileSync(new URL('../wiring.mjs', import.meta.url), 'utf8');
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  assert.doesNotMatch(fn('readHash'), /parts\[0\] === 'file'|file/, 'no address of the tab is read apart');
  assert.match(fn('readHash'), /setView\('focus', \{ push: false \}\);\n {2}showFocusRoute\(to\.parts\);$/);
  for (const [name, code] of [['app.mjs', app], ['wiring.mjs', wiring]]) assert.doesNotMatch(code, /openMovedFile|routableId|fileNode|movedFile|\/api\/artifacts/, name);
  assert.equal(EN.movedFile, undefined);
  assert.equal(KO.movedFile, undefined);
  // A Node opened from a row of a file's screen: the details show it on the Code tab, with that file marked.
  assert.ok(fn('followTarget').includes('function followTarget(nodeId, { tab, file } = {}) {'));
  assert.ok(fn('followTarget').includes('showDetail(nodeId, tab, { opened: true, file });'));
});

// The one way app.mjs opens the Review tab at an address an answer names.
const OPEN_REVIEW = 'const openReview = (address, names = []) => {\n    if (!isReviewAddress(address)) return;\n    review.knowNames(names);\n    openAddress(address);\n  };';

test('the map of the whole model is gone from the page: no screen, no gate, no link and no way back, and every opener of a Node goes to the Connections screen', () => {
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const wiring = readFileSync(new URL('../wiring.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(app, /FlowScreen|flow\.mjs|MapGate|mapGate|mapScreen|mapShown|selectOnMap|pickedOnMap|openMap\b|openMapEntry|leaveMap|openFileRoute|setupEdgeFilter|EDGE_STATUSES|center-map|#flow-|#map-back|#f-edge/);
  assert.doesNotMatch(wiring, /export class MapGate|export function leaveMap|export function openMapEntry|center: 'map'|center === 'map'/);
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  // The first tab has two centres, and it draws one of them.
  assert.ok(fn('setView').includes("function setView(view, { push = true, center = 'focus' } = {})"), 'the centre is the Connections screen unless a list is asked for');
  assert.ok(fn('setView').includes("if (view === 'focus') (state.center === 'find' ? find.show() : focus.show());"));
  assert.deepEqual([...app.matchAll(/center: '(\w+)'/g)].map((found) => found[1]).filter((name) => !['focus', 'find'].includes(name)), [], 'no other centre is asked for');
  assert.ok(fn('showCenter').includes("for (const [id, shown] of [['#focus-bar', one], ['#focus-screen', one], ['#find-screen', center === 'find']]) $(id).hidden = !shown;"));
  assert.ok(fn('start').includes('() => firstOfCenter(state.center, { focus, home, find })'));
  // What the page hands the Connections screen: the search box's own list of recent Nodes (no second
  // store), whether the screen is the one on screen, where a walk is told, and the Review tab's addresses only.
  for (const piece of ['recent: () => search.recent,', 'isOpen: () => state.view === \'focus\' && state.center === \'focus\',', 'onTarget: followTarget,',
    'openSearch: () => $(\'#search\').focus(),', OPEN_REVIEW, 'openReview,',
    'onFailure: (error) => paneFailed(error, status),']) assert.ok(fn('start').includes(piece), piece);
  assert.equal(app.split('inspan:search-recent').length, 1, 'the page keeps no list of recent Nodes itself');
  assert.ok(fn('followTarget').includes('showDetail(nodeId, tab, { opened: true, file });'), 'a Node walked to is shown in the details and counts as opened');
  assert.ok(fn('reloadAll').includes('focus.reload();'), '"model changed" reads the Node of the screen again');
  // Every opener of a Node goes to the Connections screen.
  assert.ok(fn('selectNode').includes('focus.start({ id: nodeId }, { write, entry });'));
  assert.ok(fn('openNode').includes('return selectNode(nodeId, { tab });'));
  // An address of the Connections screen shows that screen in a narrow window too, where one part is seen at a time.
  assert.match(fn('showFocusRoute'), /focus\.openRoute\(parts\);\n {2}followTarget\(focus\.target\);\n {2}setMobileTab\('center'\);/);
  assert.ok(app.includes('onNavigate: (id) => openNode(id),'), 'a link of the details');
  assert.ok(app.includes('openNode: (id) => openNode(id),\n    openFlow: (id) => openNode(id),'), 'the Business steps tab');
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  assert.doesNotMatch(html, /href="#flow|data-s="flow\.|flow\.mjs/, 'no link to the map stands in the page itself');
  // What stays in the page under a name with "flow" in it names the first tab, not the map.
  assert.deepEqual([...new Set(html.match(/\b[\w-]*flow[\w-]*\b/gi))].sort(), ['flow-center', 'flowbar', 'flowtab', 'flowview', 'openFlow', 'openFlowTitle', 'ov-open-flow'],
    'the first tab\'s own names, the steps view, and the Overview\'s button that opens a Node in the Connections tab');
});

test('a tab\'s button writes one history entry with the address of what the tab shows; the entry of the Connections screen keeps its path', async (t) => {
  const trail = [{ id: 'n_a', key: 'A-1', title: 'A', layer: 'L1', via: null }, { id: 'n_b', key: 'B-1', title: 'B', layer: 'L2', via: { type: 'depends_on', dir: 'down' } }];
  const page = { center: 'focus', focus: { address: '#focus/node/n_b', entry: { focus: { trail } } },
    overview: { selected: 'n_o' }, structure: { route: 'L1/n_lane/n_o' }, steps: { route: 'n_lane/2' }, review: { address: '#review/pair/L2-L1' } };
  const nav = fakeNav('#docs');
  writeTabEntry('focus', page, nav);
  assert.deepEqual(nav.entries.at(-1), { hash: '#focus/node/n_b', state: { focus: { trail } } }, 'the Connections tab: the Node of its screen, with the path walked to it');
  assert.equal(nav.entries.length, 2, 'one entry');
  writeTabEntry('focus', page, nav);
  assert.equal(nav.entries.length, 2, 'the address is in the bar already: nothing is added');
  // The other tabs: what each shows, and no state.
  for (const [view, hash] of [['overview', '#overview/n_o'], ['structure', '#structure/L1/n_lane/n_o'], ['steps', '#steps/n_lane/2'], ['docs', '#docs'],
    ['review', '#review/pair/L2-L1']]) {
    writeTabEntry(view, page, nav);
    assert.deepEqual(nav.entries.at(-1), { hash, state: null }, view);
  }
  assert.equal(nav.entries.length, 7);
  // Nothing picked on a tab, or its screen not made yet: the tab's bare address. The Connections tab's start has no path to keep.
  const bare = { center: 'focus', focus: { address: '#focus', entry: null }, overview: { selected: null }, structure: { route: '' }, steps: { route: '' }, review: null };
  for (const [view, parts] of [['overview', bare], ['structure', bare], ['structure', { center: 'focus' }], ['steps', bare], ['review', bare], ['focus', bare], ['overview', { center: 'focus' }], ['steps', { center: 'focus' }]]) {
    writeTabEntry(view, parts, nav);
    assert.deepEqual(nav.entries.at(-1), { hash: `#${view}`, state: null }, view);
  }
  // A list as the first tab's centre: the list's address, with how far its rows were scrolled.
  writeTabEntry('focus', { ...page, center: 'find', find: { address: '#find/nodes?row=L6', entry: { find: { top: 120 } } } }, nav);
  assert.deepEqual(nav.entries.at(-1), { hash: '#find/nodes?row=L6', state: { find: { top: 120 } } });
  // No tab's button writes an address of the map that is gone, whatever the page holds.
  assert.deepEqual(nav.hashes().filter((hash) => /^#(flow|explore)/.test(hash)), []);

  // With the screen itself: the state the button writes is the path the screen takes back from that entry.
  const tab = mount(t);
  const UX = WHOLE.result.target.id;
  await tab.open(`#focus/node/${UX}`);
  await tab.press(tab.act('row', tab.group('down', 'L4'))[0]); // a walk: UX-011 ←depends_on API-001
  const parts = () => ({ center: 'focus', focus: tab.screen, review: { address: '#review' } });
  writeTabEntry('review', parts(), tab.nav); // the Review tab's button,
  writeTabEntry('focus', parts(), tab.nav); // then the Connections tab's
  assert.deepEqual(tab.nav.hashes().slice(-2), ['#review', '#focus/node/n_api_order']);
  assert.deepEqual(tab.nav.state().focus.trail.map((step) => step.id), [UX, 'n_api_order'], 'the entry the button wrote holds the path');
  // The screen goes on to something else, and Back returns to that entry (a reload on it is the same): the path comes from its state.
  await tab.press(tab.act('home', tab.bar)[0]);
  assert.equal(tab.path(), S.focus.home);
  await tab.back();
  assert.equal(tab.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  tab.done();
});

test('each tab\'s button opens its tab, and the first tab\'s button by its own rule', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const tabs = Object.fromEntries(TABS.map((view) => [view, dom.el('button')]));
  const calls = [];
  wireTabs(tabs, { openFirstTab: (...given) => calls.push(['first', ...given]), openTab: (view) => calls.push(['tab', view]) });
  for (const view of TABS) await tabs[view].click();
  assert.deepEqual(calls, [['first'], ['tab', 'overview'], ['tab', 'structure'], ['tab', 'steps'], ['tab', 'docs'], ['tab', 'review']],
    'the first tab\'s button does not just show the tab: it comes back with the list it showed');
});

test('app.mjs hands the page\'s history and screens to the rules of the tab buttons, and the overview its way to the Review tab', () => {
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  const has = (text, piece, why) => assert.ok(text.includes(piece), why || piece);
  has(app, 'const nav = browserTrail();', 'the address and the history the rules write are the browser\'s');
  has(fn('setView'), 'if (push) writeTabEntry(view, { center: state.center, focus, find, overview, structure, steps, review }, nav);');
  // The first tab's button: the tab as it was, with its list when a list was its centre, and its centre in a narrow window.
  assert.deepEqual(fn('openFirstTab').split('\n').slice(1).map((line) => line.trim()),
    ["setView('focus', { center: state.center === 'find' ? 'find' : 'focus' });", "setMobileTab('center');"]);
  has(fn('start'), "wireTabs(Object.fromEntries(VIEWS.map((name) => [name, $(`#nav-${name}`)])), { openFirstTab, openTab: (name) => setView(name) });");
  assert.doesNotMatch(app, /#nav-\$\{name\}`\)\.addEventListener/, 'no tab button is wired beside that rule');
  assert.equal(app.split('history.pushState(').length, 2, 'the page itself adds an entry in one place more: a link of a screen to another tab (openAddress)');
  has(fn('openAddress'), "if (location.hash !== hash) history.pushState(null, '', hash);\n  readAddress();");
  // Back, Forward and a link of a screen read the address by one rule, which hands the keyboard on when its control went with its tab.
  has(fn('readAddress'), "const held = document.activeElement;\n  readHash();");
  has(fn('readAddress'), "keyboardToShown(held, shown || $('#view-title'));");
  // The overview's two controls for suggested Edges (overview-issues.test.mjs presses them) are handed the Review tab's queue.
  has(fn('start'), "openReview: () => openAddress('#review'),", 'the overview opens the Review tab by its address');
  // The Connections screen, Home and the lists are handed one other way: the Review tab at the address an answer names, and no other address.
  // The names of the Nodes a break's review entry knows go to the Review tab with it (the head of the way names them).
  has(fn('start'), OPEN_REVIEW);
  // The open-items card of Home and of the Overview opens it too: a suggested Edge of "For you" is decided there.
  // So does Home's pending-approval card (pending.mjs PendingSlot): its open review batches are listed there.
  assert.equal(app.split("openReview: () => openAddress('#review')").length, 5, 'the overview, the two open-items cards and Home\'s pending card are handed the bare tab');
  assert.equal(app.split('openReview: ').length, 5, 'and nothing else');
  assert.equal(fn('start').split(/^ {4}openReview,$/m).length, 4, 'the Connections screen, Home and the list screen: the address their answers name');
});

test('a narrow window shows one of the first tab\'s two parts at a time, the centre first, and each of its two buttons shows its part', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  const app = readFileSync(new URL('../app.mjs', import.meta.url), 'utf8');
  const fn = (name) => app.slice(app.indexOf(`function ${name}(`), app.indexOf('\n}\n', app.indexOf(`function ${name}(`)));
  const buttons =[...html.matchAll(/<button type="button" data-tab="(\w+)" data-s="mobileTabs\.(\w+)"><\/button>/g)].map((match) => [match[1], match[2]]);
  assert.deepEqual(buttons, [['center', 'center'], ['detail', 'detail']], 'the buttons, each named by its own string: the centre and the details, and no list beside them');
  assert.deepEqual([Object.keys(S.mobileTabs), S.mobileTabs.center], [['center', 'detail'], S.views.focus], 'the centre\'s button carries the tab\'s own name');
  const narrow = css.slice(css.indexOf('@media (max-width: 1023px)'));
  assert.ok(narrow.includes('.main.panes > .col { display: none !important; border: 0; }'), 'every part is hidden first');
  // One rule shows the part of the pressed button. Its two selectors stand together: a rule put
  // between them would end the list early and leave a button that shows nothing.
  assert.ok(narrow.includes(['  body[data-mobile-tab=center] .main.panes > .col.center,',
    '  body[data-mobile-tab=detail] .main.panes > .col.right { display: flex !important; }'].join('\n')), 'the rule that shows the part of the pressed button');
  assert.ok(narrow.includes('.main.panes, .main.panes.right-hidden { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto minmax(0, 1fr); }'),
    'one column as wide as the window: the buttons, and under them the part that is shown');
  assert.doesNotMatch(css, /\.col\.left\b[^{]*\.panes|panes[^{]*\.col\.left|left-hidden|--left-w|#split-left/, 'no rule lays out a part on the left of the first tab');
  // The bar of the centre wraps: the counts take a whole row and the path of the screen the next, so that
  // nothing of the bar reaches past a window of 390 px.
  assert.ok(narrow.includes('.modelcount { flex-basis: 100%; }'), 'the rows of the bar in a narrow window');
  assert.match(css, /\n\.canvasbar \{[^}]*flex-wrap: wrap;/, 'the bar wraps');
  const shown = [...narrow.matchAll(/body\[data-mobile-tab=(\w+)\]/g)].map((match) => match[1]);
  assert.deepEqual(shown, buttons.map(([tab]) => tab), 'a part for every button and no name without a button');
  for (const name of [...app.matchAll(/setMobileTab\('(\w+)'\)/g)].map((match) => match[1])) assert.ok(shown.includes(name), `setMobileTab('${name}') names a part`);
  assert.ok(fn('setMobileTab').includes('document.body.dataset.mobileTab = tab;'), 'the pressed button is told to the page as the rule reads it');
  // Which part shows: the centre when the page starts, when the tab's button is pressed, and when a list,
  // Home or a Node is opened; the details when a pick asks for one of their tabs or for a broken record's file.
  assert.ok(fn('start').includes("setMobileTab('center'); // a narrow window starts on the tab's centre"));
  for (const name of ['openList', 'openHome', 'openFirstTab', 'showFocusRoute']) assert.ok(fn(name).includes("setMobileTab('center');"), `${name} shows the centre`);
  assert.ok(fn('readHash').includes('showFocusRoute(to.parts);'), 'an address of the Connections screen shows the centre');
  assert.ok(fn('selectNode').includes("setMobileTab(tab ? 'detail' : 'center');"));
  assert.ok(fn('showBrokenRecord').includes("setMobileTab('detail');"));
});

test('a control that went with its tab or centre when the address changed hands the keyboard to the heading of what is shown now', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const doc = dom.document;
  const header = dom.el('button');
  const heading = dom.el('h2');
  heading.setAttribute('tabindex', '-1');
  const left = dom.el('main');
  const shown = dom.el('main');
  const control = dom.el('button');
  left.append(control);
  doc.body.append(header, heading, left, shown);
  // "검토 ›" (or a card's row, or Back from a list): the control is hidden with its tab, and no screen placed the keyboard.
  control.focus();
  left.hidden = true;
  assert.equal(keyboardToShown(control, heading, doc), true);
  flushFocus();
  assert.equal(doc.activeElement, heading);
  // The same after the browser drew a frame: the keyboard fell to the body.
  left.hidden = false;
  control.focus();
  left.hidden = true;
  flushFocus();
  assert.equal(keyboardToShown(control, heading, doc), true);
  assert.equal(doc.activeElement, heading);
  // A screen gave the keyboard a place of its own (the heading of a list, the button that opened it): it stays there.
  left.hidden = false;
  control.focus();
  left.hidden = true;
  const placed = dom.el('button');
  shown.append(placed);
  placed.focus();
  assert.equal(keyboardToShown(control, heading, doc), false);
  assert.equal(doc.activeElement, placed);
  // A tab's button, the search box or the body: nothing went with a tab, nothing moves.
  header.focus();
  assert.equal(keyboardToShown(header, heading, doc), false);
  assert.equal(doc.activeElement, header);
  assert.equal(keyboardToShown(doc.body, heading, doc), false);
  assert.equal(keyboardToShown(control, null, doc), false, 'an older index.html without the heading');
});

test('a row of the centre that opens the details in a narrow window hands them the keyboard; a wide window keeps it on the row', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const center = dom.el('div');
  const row = dom.el('button');
  const outside = dom.el('input');
  center.append(row);
  dom.document.body.append(center, outside);
  assert.equal(detailsTakeKeyboard(row, center, true), true);
  assert.equal(detailsTakeKeyboard(row, center, false), false);
  assert.equal(detailsTakeKeyboard(outside, center, true), false);
  assert.equal(detailsTakeKeyboard(null, center, true), false);
});
