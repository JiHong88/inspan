import assert from 'node:assert/strict';
import test from 'node:test';

import { DETAIL_LISTS, DETAIL_ROWS, DetailPanel, HISTORY_PAGE, LINKS_OPEN, addHistoryPage, appendPage, approvalReason, approvalRequirement, bindingTarget, brief,
  diffValue, edgeGroups, historyCommandShort, historyRemaining, historyState, incompleteFor, listFacts, operationCounts, reasonLabel, relevance, rowKey, runTone,
  lagBadge, sideGroups, verificationBadges, workingCopy } from '../detail.mjs';
import { errorLines } from '../dom.mjs';
import { reportOpened } from '../wiring.mjs';
import { installDom, installFetch, settled } from './fake-dom.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';

// One /api/history page as the server sends it (gui_api.history_list): ChangeSets newest first, the
// command of this page, and `shown`: the one command for every row down to the end of this page, as
// far as one `inspan log` call prints (100 rows).
const LOG = 'inspan log --node n_a';
function page(total, offset, limit = HISTORY_PAGE) {
  const ids = [];
  for (let i = offset; i < Math.min(total, offset + limit); i += 1) ids.push(`chg_${String(total - i).padStart(3, '0')}`);
  const gui = { cli: `${LOG} --limit ${limit} --offset ${offset} --project /app` };
  const rows = Math.min(offset + ids.length, 100);
  if (ids.length) gui.shown = { cli: `${LOG} --limit ${rows} --offset 0 --project /app`, rows };
  return { result: { items: ids.map((changeSetId) => ({ changeSetId })), total, limit, offset, hasMore: offset + ids.length < total }, gui };
}

test('the history tab reaches the oldest ChangeSet page by page', () => {
  const state = historyState();
  assert.equal(historyRemaining(state), 0, 'nothing is offered before the first page');
  assert.equal(addHistoryPage(state, page(29, 0)).length, 20);
  assert.deepEqual([state.items.length, state.total, state.offset, state.hasMore], [20, 29, 20, true]);
  assert.equal(historyRemaining(state), 9, 'the button says how many rows the next request brings');
  const rest = addHistoryPage(state, page(29, state.offset));
  assert.equal(rest.length, 9);
  assert.equal(rest[0].changeSetId, 'chg_009', 'the new rows start where the list ended');
  assert.equal(state.items[state.items.length - 1].changeSetId, 'chg_001', 'the creating ChangeSet is listed');
  assert.deepEqual([state.items.length, state.offset, state.hasMore, historyRemaining(state)], [29, 29, false, 0]);
});

test('the command of the history card prints the rows the card shows, as far as one command can', () => {
  const state = historyState();
  addHistoryPage(state, page(129, 0));
  assert.deepEqual([state.cli, state.cliRows, historyCommandShort(state)], [`${LOG} --limit 20 --offset 0 --project /app`, 20, 0]);
  addHistoryPage(state, page(129, 20));
  assert.deepEqual([state.cli, state.cliRows, historyCommandShort(state)], [`${LOG} --limit 40 --offset 0 --project /app`, 40, 0],
    'not the command of the first page: that one prints 20 of the 40 rows');
  for (const offset of [40, 60, 80]) addHistoryPage(state, page(129, offset));
  assert.deepEqual([state.items.length, state.cli, historyCommandShort(state)], [100, `${LOG} --limit 100 --offset 0 --project /app`, 0]);
  // One `inspan log` call prints at most 100 ChangeSets: past that the card says how many its command prints.
  addHistoryPage(state, page(129, 100));
  assert.deepEqual([state.items.length, state.cli, state.cliRows, historyCommandShort(state)],
    [120, `${LOG} --limit 100 --offset 0 --project /app`, 100, 100]);
  // An empty page (the list changed meanwhile) names no rows: the command of the rows on screen stays.
  addHistoryPage(state, page(129, 129));
  assert.deepEqual([state.cli, state.cliRows], [`${LOG} --limit 100 --offset 0 --project /app`, 100]);
  // A server from before `gui.shown`, and a record without history: the command of the first page.
  const old = historyState();
  addHistoryPage(old, { result: page(29, 0).result, gui: { cli: 'first' } });
  addHistoryPage(old, { result: page(29, 20).result, gui: { cli: 'second' } });
  assert.deepEqual([old.cli, old.cliRows, historyCommandShort(old)], ['first', null, 0]);
  const none = historyState();
  addHistoryPage(none, page(0, 0));
  assert.deepEqual([none.cli, historyCommandShort(none)], [`${LOG} --limit 20 --offset 0 --project /app`, 0]);
  for (const table of [en.S, ko.S]) assert.match(table.hist.commandPrints(100), /100/);
});

// A details panel on the stand-in DOM (tests/fake-dom.mjs): `tab(name)` draws one tab of the Node
// into a pane, reading what it needs through `answer(url)`.
function panelOn(t, answer, node = { id: 'n_a', key: 'FEAT-001', title: 'A feature' }) {
  const dom = installDom();
  const net = installFetch(answer);
  t.after(() => { net.remove(); dom.remove(); });
  const panel = Object.create(DetailPanel.prototype);
  Object.assign(panel, { nodeId: node.id, prefix: '', extra: {}, toast() {}, payload: { result: { node }, gui: { cli: {} } } });
  const pane = dom.el('div');
  return { dom, pane, asked: net.asked,
    async tab(name) {
      pane.replaceChildren(panel[`tab_${name}`]());
      await settled();
      return pane;
    } };
}

test('the history tab offers "show n more" while older ChangeSets remain, and takes it away with the oldest', async (t) => {
  const offset = (url) => Number(new URL(url, 'http://gui').searchParams.get('offset'));
  const { dom, pane, asked, tab } = panelOn(t, (url) => page(29, offset(url)));
  await tab('history');
  const more = pane.querySelector('.hmore button');
  const command = () => pane.querySelectorAll('h4 > button.cli').map((button) => [button.textContent, button.title.split('\n')[1]]);
  const first = pane.querySelector('h4 > button.cli');
  assert.deepEqual(command(), [[`${LOG} --limit 20 --offset 0`, `${LOG} --limit 20 --offset 0 --project /app`]]);
  assert.equal(pane.querySelectorAll('.hrow').length, 20);
  assert.equal(pane.querySelector('h4 > span').textContent, `${en.S.history} 29`, 'the card counts every ChangeSet, not the page');
  assert.equal(pane.querySelector('.hmore span').textContent, en.S.hist.shown(20, 29));
  assert.deepEqual([more.hidden, more.disabled, more.textContent], [false, false, en.S.hist.more(9)], 'the button is there and says what it brings');
  await more.click();
  const rows = pane.querySelectorAll('.hrow');
  assert.equal(rows.length, 29, 'the next page is added below the first');
  assert.deepEqual(asked.map(offset), [0, 20], 'one request per page, from where the list ended');
  assert.equal(pane.querySelector('.hmore span').textContent, en.S.hist.shown(29, 29));
  assert.deepEqual(command(), [[`${LOG} --limit 29 --offset 0`, `${LOG} --limit 29 --offset 0 --project /app`]],
    'the one command in the header prints the 29 rows now on the card');
  assert.notEqual(pane.querySelector('h4 > button.cli'), first, 'a new button: the old one would copy the old command');
  assert.equal(more.hidden, true, 'the creating ChangeSet is listed: nothing more to ask for');
  assert.equal(dom.document.activeElement, rows[20].querySelector('.hhead'), 'a keyboard user goes on from the first new row');
});

test('the panel keeps why a read failed, so the page can drop a Node that is gone from the recent list', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const panel = Object.create(DetailPanel.prototype);
  Object.assign(panel, { root: dom.el('div'), cache: new Map(), prefix: '', extra: {}, tab: 'content', toast() {} });
  const drawn = [];
  panel.render = () => drawn.push(panel.payload.result.node.id);
  const calls = [];
  const search = { remember: (node) => calls.push(['remember', node.id]), forget: (id) => calls.push(['forget', id]) };
  const gone = Object.assign(new Error('node not found: n_gone'), { code: 'NOT_FOUND' });

  await panel.show('n_gone', null, async () => { throw gone; });
  assert.equal(panel.error, gone);
  assert.equal(panel.root.querySelector('.error').dataset.code, 'NOT_FOUND', 'the pane says so');
  reportOpened(search, panel, 'n_gone');
  await panel.show('n_a', null, async () => ({ result: { node: { id: 'n_a', key: 'FEAT-001', title: 'A', layer: 'L6', type: 'feature' } }, gui: {} }));
  assert.deepEqual([panel.error, drawn], [null, ['n_a']], 'the next read starts clean');
  reportOpened(search, panel, 'n_a');
  assert.deepEqual(calls, [['forget', 'n_gone'], ['remember', 'n_a']]);

  // A read the viewer has left behind fails: the Node on screen is not the one that is gone.
  let fail;
  const slow = panel.show('n_slow', null, () => new Promise((_, reject) => { fail = reject; }));
  const back = panel.show('n_a');
  fail(gone);
  await Promise.all([slow, back]);
  assert.deepEqual([panel.nodeId, panel.error], ['n_a', null]);
  reportOpened(search, panel, 'n_slow');
  assert.equal(calls.length, 2);
});

test('a broken record whose read fails gives the keyboard to [Try again], and a Node shown later does not take it', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const root = dom.el('div');
  dom.document.body.append(root);
  const panel = new DetailPanel(root, { onNavigate() {}, toast() {} });
  const busy = Object.assign(new Error('the store is busy'), { code: 'STORE_BUSY' });
  let fails = true;
  const broken = async () => { if (fails) throw busy; return { result: { broken: { id: 'e_x', entity: 'edge', cause: 'invalid_json', path: 'edges/e_x.json' } }, gui: { neighbors: {} } }; };
  panel.restoreFocus = true; // the row picked hides with the centre (app.mjs showBrokenRecord)
  await panel.show('path:edges/e_x.json', null, broken);
  const retry = root.querySelector('[data-act=retry]');
  assert.equal(root.querySelector('.error').dataset.code, 'STORE_BUSY');
  assert.ok(dom.document.activeElement === retry, 'the keyboard is on [Try again], not lost');
  assert.equal(panel.restoreFocus, false);
  fails = false;
  await retry.click();
  await settled();
  assert.ok(dom.document.activeElement === root.querySelector('[role=tab][aria-selected=true]'), 'after [Try again] the keyboard is on the tab shown');
  // The keyboard elsewhere (a Node picked in the centre of a wide window): the details do not take it.
  panel.restoreFocus = true;
  fails = true;
  await panel.show('path:edges/e_y.json', null, broken);
  const outside = dom.el('button');
  dom.document.body.append(outside);
  outside.focus();
  await panel.show('n_a', null, async () => ({ result: { node: { id: 'n_a', key: 'FEAT-001', title: 'A', layer: 'L6', type: 'feature', lifecycle: 'active', revision: 1 } }, gui: {} }));
  assert.ok(root.querySelector('[role=tab]'), 'the Node is drawn');
  assert.ok(dom.document.activeElement === outside, 'the keyboard stays where it was');
});

test('a history that fits one page draws no "show more"', async (t) => {
  const { pane, tab } = panelOn(t, () => page(3, 0));
  await tab('history');
  assert.equal(pane.querySelectorAll('.hrow').length, 3);
  assert.equal(pane.querySelector('.hmore button').hidden, true);
  assert.equal(pane.querySelector('h4 > button.cli').textContent, `${LOG} --limit 3 --offset 0`);
});

test('a card with more rows than one command prints says how many the command prints', async (t) => {
  const offset = (url) => Number(new URL(url, 'http://gui').searchParams.get('offset'));
  const { pane, tab } = panelOn(t, (url) => page(130, offset(url)));
  await tab('history');
  const more = pane.querySelector('.hmore button');
  for (let pages = 1; pages < 5; pages += 1) await more.click();
  assert.equal(pane.querySelector('.hmore span').textContent, en.S.hist.shown(100, 130), '100 rows: the command still prints them all');
  await more.click();
  assert.equal(pane.querySelectorAll('.hrow').length, 120);
  assert.equal(pane.querySelector('.hmore span').textContent, `${en.S.hist.shown(120, 130)} · ${en.S.hist.commandPrints(100)}`);
  assert.equal(pane.querySelector('h4 > button.cli').textContent, `${LOG} --limit 100 --offset 0`);
});

test('the Code tab marks a run that found no tests as a warning: its badge takes the tone of runTone', async (t) => {
  const run = (outcome, freshness) => ({ freshness, record: { outcome, request: { finishedAt: '2026-01-02T03:04:05Z', command: { argv: ['pytest', '-q'] } } } });
  const { pane, tab } = panelOn(t, () => ({ result: { codeTargets: { targets: [], related: [] },
    testRuns: { items: [run('passed', 'current'), run('no_tests', 'current'), run('failed', 'stale'), run('some_future_outcome', 'stale')] } },
  gui: { cli: { codeTargets: 'inspan code targets FEAT-001', testRuns: 'inspan test runs --node FEAT-001' } } }));
  await tab('code');
  assert.deepEqual(pane.querySelectorAll('.badge').map((badge) => [badge.textContent, badge.className]), [
    ['passed', 'badge plain ok'], ['no_tests', 'badge plain warn'], ['failed', 'badge plain err'], ['some_future_outcome', 'badge plain warn']]);
});

// A whole details panel on the stand-in DOM, opened with show() as the page opens a Node. Every Node
// has the same four file rows; `gate` (when given) holds each code answer until the test lets it go.
function openedPanel(t, gate = null, paths = ['src/a.py', 'src/b.py', 'src/b.py', 'src/c.py']) {
  const dom = installDom();
  const target = (path, relation) => ({ path, relation, status: 'confirmed', evidence: { level: 'linked', observation: { state: 'unobserved' } } });
  const code = { result: { codeTargets: { targets: [target(paths[0], 'implements'), target(paths[1], 'implements'), target(paths[2], 'verifies'),
    target(paths[3], 'implements')], related: [{ path: 'src/b.py', imports: ['a'], artifactId: 'a_b' }] }, testRuns: { items: [] } },
  gui: { cli: { codeTargets: 'inspan code-targets', testRuns: 'inspan test-run show' } } };
  const net = installFetch(async (url) => {
    const id = /\/api\/nodes\/([^/]+)/.exec(url)[1];
    if (!url.endsWith('/code-targets')) {
      return { result: { node: { id, key: id.toUpperCase(), title: `Node ${id}`, layer: 'L4', type: 'api', lifecycle: 'draft', revision: 1 } }, gui: {} };
    }
    if (gate) await new Promise((resolve) => { gate.push({ id, resolve }); });
    return code;
  });
  t.after(() => { net.remove(); dom.remove(); });
  const panel = new DetailPanel(dom.el('div'), { onNavigate() {}, toast() {} });
  const rows = () => panel.root.querySelectorAll('ul.targets li').map((row) => ({ path: row.querySelector('.path').textContent,
    found: row.classList.contains('found'), label: (row.querySelector('.pill.found') || { textContent: null }).textContent, scrolled: row.scrolledTo || 0 }));
  return { panel, rows, marked: () => rows().filter((row) => row.found || row.label) };
}

test('a Node opened from a file row of the search box shows that file marked on its Code tab, and brings it into sight once', async (t) => {
  const { panel, rows, marked } = openedPanel(t);
  await panel.show('n_a', 'code', undefined, { file: 'src/b.py' });
  await settled();
  assert.deepEqual(rows().slice(0, 4).map((row) => [row.path, row.found, row.label, row.scrolled]), [
    ['src/a.py', false, null, 0], ['src/b.py', true, en.S.codeFound, 1], ['src/b.py', true, en.S.codeFound, 0], ['src/c.py', false, null, 0]],
  'every row of the file, the first one scrolled to');
  assert.equal(marked().length, 2, 'only the rows of the linked files: not the file that imports them');
  assert.equal(rows().length, 5);
  // The row is scrolled to once it is on the page (in the panel), to the middle of the pane; the label says why it is marked.
  const first = panel.root.querySelector('li.found');
  assert.equal(first.scrolledIn.top, panel.root, 'scrolled to after the rows were put into the panel, not before');
  assert.deepEqual(first.scrolledIn.options, { block: 'center' });
  assert.equal(first.querySelector('.pill.found').getAttribute('title'), en.S.codeFoundTitle);
  // Another tab and back within the same opening: the mark is still there, nothing scrolls again.
  panel.switchTab('content');
  panel.switchTab('code');
  await settled();
  assert.deepEqual(marked().map((row) => [row.path, row.scrolled]), [['src/b.py', 0], ['src/b.py', 0]]);
  // A file the Node is not linked to (the binding went away since the search): no row is marked, nothing fails.
  await panel.show('n_a', 'code', undefined, { file: 'src/gone.py' });
  await settled();
  assert.deepEqual([rows().length, marked().length], [5, 0]);
  for (const table of [en.S, ko.S]) assert.ok(table.codeFound && table.codeFoundTitle);
});

test('only the searched file is marked: a file of the same name in another folder is not', async (t) => {
  const { panel, marked } = openedPanel(t, null, ['lib/b.py', 'src/b.py', 'src/sub/b.py', 'b.py']);
  await panel.show('n_a', 'code', undefined, { file: 'src/b.py' });
  await settled();
  assert.deepEqual(marked().map((row) => [row.path, row.scrolled]), [['src/b.py', 1]]);
});

test('the searched file is marked whichever Unicode form its path is stored in', async (t) => {
  // A Korean file name: macOS hands it over decomposed (NFD), and the model keeps what it was given. The search box shows it composed (NFC).
  const composed = 'src/품목Service.java';
  const stored = composed.normalize('NFD');
  assert.notEqual(stored, composed);
  const { panel, rows, marked } = openedPanel(t, null, ['src/a.py', stored, `${stored}.orig`, composed]);
  await panel.show('n_a', 'code', undefined, { file: composed });
  await settled();
  assert.deepEqual(marked().map((row) => [row.path, row.scrolled]), [[stored, 1], [composed, 0]], 'both forms of the same path, and not a file whose path only starts with it');
  assert.equal(rows()[1].path, stored, 'the row still shows the path as the model has it');
  // The other way round: the opening carries the decomposed form.
  await panel.show('n_a', 'code', undefined, { file: stored });
  await settled();
  assert.deepEqual(marked().map((row) => row.path), [stored, composed]);
});

test('the mark of the searched file does not outlive its opening: another Node, or the same Node opened another way, shows none', async (t) => {
  const { panel, rows, marked } = openedPanel(t);
  await panel.show('n_a', 'code', undefined, { file: 'src/b.py' });
  await settled();
  assert.equal(marked().length, 2);
  await panel.show('n_b'); // another Node (the list, the map): its files are the same paths here
  await settled();
  assert.deepEqual([panel.tab, rows().length, marked().length], ['code', 5, 0]);
  await panel.show('n_a', 'code', undefined, { file: 'src/b.py' });
  await settled();
  assert.equal(marked().length, 2);
  await panel.show('n_a'); // the same Node, opened by the list or an address
  await settled();
  assert.deepEqual([rows().length, marked().length], [5, 0]);
  assert.equal(panel.found, null);
});

test('a code answer that comes after the viewer opened something else marks nothing', async (t) => {
  const gate = [];
  const { panel, rows, marked } = openedPanel(t, gate);
  const let_go = async (id) => { gate.splice(gate.findIndex((held) => held.id === id), 1)[0].resolve(); await settled(); };
  await panel.show('n_a', 'code', undefined, { file: 'src/b.py' });
  await settled();
  await panel.show('n_b'); // before the files of n_a arrived
  await settled();
  assert.deepEqual(gate.map((held) => held.id), ['n_a', 'n_b']);
  await let_go('n_a');
  assert.equal(rows().length, 0, 'the late answer draws nothing over n_b');
  await let_go('n_b');
  assert.deepEqual([panel.nodeId, rows().length, marked().length], ['n_b', 5, 0]);
  // The same Node opened another way while its files were still being read: both answers, no mark.
  await panel.show('n_c', 'code', undefined, { file: 'src/b.py' });
  await settled();
  await panel.show('n_c');
  await settled();
  for (const held of [...gate]) await let_go(held.id);
  assert.deepEqual([panel.nodeId, rows().length, marked().length], ['n_c', 5, 0]);
});

test('a long history offers a full page at a time and never a row twice', () => {
  const state = historyState();
  addHistoryPage(state, page(96, 0));
  assert.equal(historyRemaining(state), HISTORY_PAGE);
  // Two ChangeSets were applied between the requests: the second page starts with two rows already listed.
  const fresh = addHistoryPage(state, page(98, 20));
  assert.equal(fresh.length, 18);
  assert.equal(new Set(state.items.map((item) => item.changeSetId)).size, state.items.length);
  assert.deepEqual([state.total, state.offset, state.hasMore], [98, 40, true]);
  // A page that brings nothing new still moves on, so the list cannot ask for the same page forever.
  const stuck = historyState();
  addHistoryPage(stuck, page(30, 0));
  assert.equal(addHistoryPage(stuck, page(30, 0)).length, 0);
  assert.equal(historyRemaining({ ...stuck, total: 20, offset: 20, hasMore: true }), 1, 'hasMore always offers at least one row');
});

test('the roles of inspan log --node are words, an attempt-only role says so, and each is listed once', () => {
  const labels = en.S.hist.role;
  const attempt = en.S.hist.attempt;
  assert.deepEqual(relevance(['operation', 'approval_scope'], labels, attempt), [labels.operation, labels.approval_scope]);
  assert.deepEqual(relevance(['operation', 'attempt_operation'], labels, attempt), [labels.operation]);
  assert.deepEqual(relevance(['attempt_impact'], labels, attempt), [attempt(labels.impact)]);
  assert.deepEqual(relevance(['future_role'], labels, attempt), ['future_role'], 'an unknown role is shown as it is');
  assert.deepEqual(relevance(undefined, labels, attempt), []);
  for (const table of [en.S, ko.S]) {
    for (const role of ['operation', 'trigger', 'impact', 'impact_reference', 'approval_scope', 'edge_endpoint', 'view_reference',
      'artifact_binding', 'trash_entry', 'restructuring_context']) {
      assert.equal(typeof table.hist.role[role], 'string', role);
    }
  }
});

test('a trace is summarised by what it did and what approval it needed', () => {
  assert.deepEqual(operationCounts([{ entity: 'node', action: 'create' }, { entity: 'edge', action: 'create' },
    { entity: 'node', action: 'create' }]), [['node.create', 2], ['edge.create', 1]]);
  assert.deepEqual(operationCounts(undefined), []);
  // `requiredBy` as Core writes it (approval._required_by): a rule, for the Balanced review a reason
  // code, and an English sentence.
  const requirement = { required: true, effectiveMode: 'balanced', requiredBy: [
    { rule: 'balanced_review', reason: 'confirmed_relationship', message: 'Balanced: creates or confirms a confirmed relation' },
    { rule: 'balanced_review', reason: 'confirmed_relationship', message: 'Balanced: creates or confirms a confirmed relation' },
    { rule: 'balanced_review', reason: 'impact_review', nodeIds: ['n_a'],
      message: 'Balanced: leaves impact candidates to review (see impactAnalysis.causes) (n_a: depends_on)' },
    { rule: 'strict_mode', layers: ['L1', 'L2'], message: 'Strict mode always requires approval for layer(s) L1, L2' },
    { rule: 'explicit_risk', risks: ['delete'], message: 'approval.requiresExplicitApprovalFor names delete' },
    { rule: 'always_explicit', message: 'a repair is always approved by a human at a terminal' },
    { rule: 'rule_of_a_later_core', message: 'Something this page has no label for' },
    { rule: 'balanced_review', reason: 'reason_of_a_later_core' },
    { rule: 'bare_rule' }] };
  // English: Core's sentence goes on from the label, so it is shown alone, once.
  assert.deepEqual(approvalRequirement({ approvalRequirement: requirement }, en.S.hist), { required: true, mode: 'balanced', reasons: [
    { label: 'Balanced: creates or confirms a confirmed relation', detail: '' },
    { label: 'Balanced: leaves impact candidates to review (see impactAnalysis.causes) (n_a: depends_on)', detail: '' },
    { label: 'Strict mode always requires approval for layer(s) L1, L2', detail: '' },
    { label: en.S.hist.rule.explicit_risk, detail: 'approval.requiresExplicitApprovalFor names delete' },
    { label: en.S.hist.rule.always_explicit, detail: '' },
    { label: 'Something this page has no label for', detail: '' },
    { label: 'reason_of_a_later_core', detail: '' },
    { label: 'bare_rule', detail: '' }] });
  // Korean: the label of the rule, and Core's English sentence under it.
  const K = ko.S.hist;
  assert.deepEqual(approvalRequirement({ approvalRequirement: requirement }, K).reasons, [
    { label: K.balancedRule(K.balanced.confirmed_relationship), detail: 'Balanced: creates or confirms a confirmed relation' },
    { label: K.balancedRule(K.balanced.impact_review),
      detail: 'Balanced: leaves impact candidates to review (see impactAnalysis.causes) (n_a: depends_on)' },
    { label: K.rule.strict_mode, detail: 'Strict mode always requires approval for layer(s) L1, L2' },
    { label: K.rule.explicit_risk, detail: 'approval.requiresExplicitApprovalFor names delete' },
    { label: K.rule.always_explicit, detail: 'a repair is always approved by a human at a terminal' },
    { label: 'Something this page has no label for', detail: '' },
    { label: 'reason_of_a_later_core', detail: '' },
    { label: 'bare_rule', detail: '' }]);
  for (const reason of approvalRequirement({ approvalRequirement: requirement }, K).reasons.slice(0, 5)) {
    assert.match(reason.label, /[가-힣]/, 'a Korean label');
  }
  assert.deepEqual(approvalReason({ rule: 'strict_mode' }, K), { label: K.rule.strict_mode, detail: '' }, 'a rule without a sentence');
  assert.equal(reasonLabel({ rule: 'balanced_review', reason: 'rollback' }, K), K.balancedRule(K.balanced.rollback));
  assert.equal(reasonLabel({ rule: 'balanced_review' }, K), null);
  assert.equal(reasonLabel({ rule: 'rollback' }, K), null, 'a reason code is not a rule');
  assert.deepEqual(approvalRequirement({ approvalRequirement: null, transactions: [{ approvalRequirement: { required: false, effectiveMode: 'autonomous' } }] }),
    { required: false, mode: 'autonomous', reasons: [] }, 'an attempt that was not applied still tells its requirement');
  assert.equal(approvalRequirement({ transactions: [] }), null);
  assert.equal(approvalRequirement({}), null);
});

test('an unfolded history row lists each approval reason by its label and keeps what else Core said under it', (t) => {
  // The page's language is fixed when it loads (English under Node), so the row is drawn in English;
  // the Korean labels go through the same approvalReason, tested above.
  const trace = { result: { executionStatus: 'committed', approvalRequirement: { required: true, effectiveMode: 'balanced', requiredBy: [
    { rule: 'balanced_review', reason: 'relationship_update', message: 'Balanced: changes an existing Edge' },
    { rule: 'explicit_risk', risks: ['delete'], message: 'approval.requiresExplicitApprovalFor names delete' },
    { rule: 'rule_of_a_later_core', message: 'A later rule' }] } }, gui: { cli: 'inspan trace chg_001' } };
  const item = { changeSetId: 'chg_001', approval: { status: 'approved', approvedVia: 'non_interactive' } };
  const dom = installDom();
  t.after(dom.remove);
  const panel = Object.create(DetailPanel.prototype);
  Object.assign(panel, { nodeId: 'n_a', prefix: '', toast() {} });
  const rows = panel.traceSummary(item, trace).querySelectorAll('.reasons li').map((row) => {
    const core = row.querySelector('small.core');
    return [row.childNodes[0].textContent, core ? [core.textContent, core.getAttribute('lang')] : null];
  });
  assert.deepEqual(rows, [['Balanced: changes an existing Edge', null],
    [en.S.hist.rule.explicit_risk, ['approval.requiresExplicitApprovalFor names delete', 'en']],
    ['A later rule', null]]);
});

test('a diff value is shown whole: short on one line, long as indented JSON, a missing side as a dash', () => {
  assert.equal(diffValue(undefined), '—');
  assert.equal(diffValue(null), 'null');
  assert.equal(diffValue('draft'), '"draft"');
  assert.equal(diffValue(['a', 'b']), '["a","b"]');
  const text = '가'.repeat(200);
  assert.equal(diffValue(text), JSON.stringify(text), 'a long string stays one wrapped line');
  const rules = Array.from({ length: 8 }, (_, i) => `규칙 ${i}: 운송장 상태는 한 방향으로만 바뀐다.`);
  const shown = diffValue(rules);
  assert.ok(shown.includes('\n'), 'a long list is one item per line');
  assert.deepEqual(JSON.parse(shown), rules, 'nothing is cut');
});

test('a binding names the part of the Node it points at', () => {
  const node = { title: '웨이브 생성', content: { steps: [{ step: '주문 수집' }, { name: '할당' }, { step: '웨이브 생성', actor: '시스템' }, ['x']],
    rules: ['재고는 음수가 될 수 없다.'], 'a/b': { '~x': '경로' }, long: 'x'.repeat(200) } };
  assert.equal(bindingTarget(node, null), null, 'no nodePath: the whole Node');
  assert.equal(bindingTarget(node, ''), null);
  assert.deepEqual(bindingTarget(node, '/content/steps/2'), { path: '/content/steps/2', label: '웨이브 생성' });
  assert.deepEqual(bindingTarget(node, '/content/steps/1'), { path: '/content/steps/1', label: '할당' });
  assert.deepEqual(bindingTarget(node, '/content/rules/0'), { path: '/content/rules/0', label: '재고는 음수가 될 수 없다.' });
  assert.deepEqual(bindingTarget(node, '/content/a~1b/~0x'), { path: '/content/a~1b/~0x', label: '경로' }, 'JSON Pointer escapes');
  assert.deepEqual(bindingTarget(node, '/content/steps/9/step'), { path: '/content/steps/9/step', label: '' }, 'a path that no longer exists still shows');
  assert.deepEqual(bindingTarget(node, '/content/steps/3'), { path: '/content/steps/3', label: '' });
  assert.deepEqual(bindingTarget(node, '/content/steps'), { path: '/content/steps', label: '' });
  assert.equal(bindingTarget(node, '/content/long').label.length, 80);
  assert.deepEqual(bindingTarget(null, '/content/steps/0'), { path: '/content/steps/0', label: '' });
});

test('only a failed test run is an error', () => {
  assert.equal(runTone('passed'), 'ok');
  assert.equal(runTone('failed'), 'err');
  assert.equal(runTone('no_tests'), 'warn');
  assert.equal(runTone('some_future_outcome'), 'warn');
});

test('an incomplete traversal names its records; the links tab keeps the Edges of its own Node', () => {
  const records = { nodes: [{ id: 'n_broken', key: 'FEAT-025' }], edges: [
    { id: 'e_1', from: 'n_a', to: 'n_broken', state: 'detached' }, { id: 'e_2', from: 'n_x', to: 'n_y', state: 'broken' },
    { id: 'e_3', state: 'broken', path: 'model/edges/e_3.json' }] };
  assert.equal(incompleteFor(undefined), null, 'a complete result says nothing');
  assert.equal(incompleteFor({ nodes: [], edges: [] }), null);
  assert.deepEqual(incompleteFor(records), records);
  assert.deepEqual(incompleteFor(records, 'n_a'), { nodes: [], edges: [records.edges[0]] });
  assert.equal(incompleteFor(records, 'n_other'), null, 'no note on a Node none of them touches');
});

test('an error box says the cause once, in the UI language where the code has a message', () => {
  const core = 'source file changed after indexing: docs/a.md';
  assert.deepEqual(errorLines({ code: 'SOURCE_CHANGED', message: core }),
    { headline: en.MESSAGES.SOURCE_CHANGED, code: 'SOURCE_CHANGED', detail: core });
  assert.deepEqual(errorLines({ code: 'SOME_CORE_CODE', message: core }), { headline: core, code: 'SOME_CORE_CODE', detail: '' },
    'Core\'s own text is not printed twice');
  assert.deepEqual(errorLines({ code: 'NOT_FOUND' }), { headline: en.MESSAGES.NOT_FOUND, code: 'NOT_FOUND', detail: '' });
  for (const messages of [en.MESSAGES, ko.MESSAGES]) {
    for (const code of ['INVALID_MODEL', 'SOURCE_CHANGED', 'FOLDER_MISSING']) assert.equal(typeof messages[code], 'string', code);
  }
  assert.match(ko.MESSAGES.SOURCE_CHANGED, /[가-힣]/);
});

test('the reference counts say what they count, and a journal-only repair promises no rewrite', () => {
  for (const table of [en.S, ko.S]) {
    assert.notEqual(table.referencesShort(1, 2, 10), table.referencesShort(1, 2, 9));
    assert.notEqual(table.artifactBindings(10), table.artifactBindings(9));
    assert.equal(typeof table.artifactFiles, 'string');
    assert.match(table.broken.dropped('bindings'), /Proposal/);
    assert.notEqual(table.broken.droppedOnly('bindings'), table.broken.dropped('bindings'));
    assert.match(table.broken.droppedOnly('bindings'), /bindings/);
  }
  assert.match(en.S.referencesShort(1, 2, 10), /bindings/i, 'the content tab counts bindings, the references tab files');
  assert.doesNotMatch(en.S.broken.droppedOnly('bindings'), /rewrite keeps/);
});

// Same cases as test_brief_is_the_summary_else_the_first_sentence_of_the_description in tests/test_gui_api.py.
const BRIEF_CASES = [
  ['첫 문장이다. 둘째 문장이다.', 160, '첫 문장이다.'],
  ['Ends here!  Next one', 160, 'Ends here!'],
  ['v1.2 keeps   its\nwords. Then more', 160, 'v1.2 keeps its words.'],
  ['목록。다음', 160, '목록。'],
  ['no full stop at all', 160, 'no full stop at all'],
  ['x'.repeat(30), 10, `${'x'.repeat(9)}…`],
  ['\u{1F600}'.repeat(12), 10, `${'\u{1F600}'.repeat(9)}…`],
];

test('the header brief is the summary whole, else the first sentence of the description', () => {
  for (const [description, limit, text] of BRIEF_CASES) assert.equal(brief({ content: { description } }, limit).text, text, description);
  assert.deepEqual(brief({ summary: ' 요약 ', content: { description: '설명.' } }), { text: '요약', source: 'summary', cut: false });
  assert.deepEqual(brief({ summary: 's'.repeat(400) }).text.length, 400, 'a summary is never cut');
  assert.deepEqual(brief({ content: { description: '한 문장.' } }), { text: '한 문장.', source: 'description', cut: false });
  assert.equal(brief({ content: { description: '한 문장. 더.' } }).cut, true);
  for (const node of [{}, { summary: '  ', content: { states: [] } }, { content: { description: 3 } }, null]) {
    assert.deepEqual(brief(node), { text: '', source: null, cut: false });
  }
});

test('Edges of one side are grouped by type, types in name order', () => {
  const groups = edgeGroups([{ id: 'e1', type: 'refines' }, { id: 'e2', type: 'depends_on' }, { id: 'e3', type: 'refines' }]);
  assert.deepEqual(groups.map((g) => [g.type, g.edges.map((e) => e.id)]), [['depends_on', ['e2']], ['refines', ['e1', 'e3']]]);
});

// A whole Node as GET /api/nodes/{id} answers (gui_api.node_detail), opened in a panel built as the page builds it.
function nodePayload(node = {}) {
  const label = (id, key, layer = 'L4') => ({ id, key, title: `${key} title`, layer, type: 'feature', lifecycle: 'draft', revision: 1 });
  return { result: {
    node: { id: 'n_a', key: 'FEAT-001', title: 'A feature', layer: 'L4', type: 'feature', lifecycle: 'draft', revision: 2, hash: 'f'.repeat(64),
      content: { description: '할 일을 관리한다. 둘째 문장.', owner: 'ops', rules: ['r1', 'r2'], scenarios: ['s1'] }, ...node },
    edges: [{ id: 'e1', from: 'n_b', to: 'n_a', type: 'depends_on', status: 'confirmed' },
      { id: 'e2', from: 'n_c', to: 'n_a', type: 'depends_on', status: 'suggested' },
      { id: 'e3', from: 'n_a', to: 'n_d', type: 'implements', status: 'confirmed' },
      { id: 'e4', from: 'n_a', to: 'n_gone', type: 'refines', status: 'confirmed' }],
    references: { references: [{ entity: 'edge', targetId: 'e1', path: '/content/rules', revision: 1 }] }, views: [], artifacts: [],
    impact: [{ nodeId: 'n_b', depth: 1, viaEdgeIds: ['e1'] }],
    contentSchema: { contentValidation: { status: 'valid', contract: { schemaId: 'core.description' } }, errors: ['/content/owner: too short'] } },
  gui: { neighbors: { n_b: label('n_b', 'API-002'), n_c: label('n_c', 'API-003'), n_d: label('n_d', 'TST-004', 'L5') },
    neighborSummaries: { n_b: 'B 요약.' }, suggestedNeighbors: [], cli: { node: 'inspan get n_a', edges: 'inspan edges --node n_a' } } };
}

async function nodePanel(t, payload = nodePayload()) {
  const dom = installDom();
  t.after(dom.remove);
  const opened = [];
  const panel = new DetailPanel(dom.el('div'), { onNavigate: (id) => opened.push(id), toast() {} });
  await panel.show('n_a', null, async () => payload);
  return { panel, root: panel.root, opened };
}

test('the header says what the Node is before any tab: its brief and counts that open their tabs', async (t) => {
  const { panel, root } = await nodePanel(t);
  const said = root.querySelector('.nodehead p.nodesum');
  assert.equal(said.textContent, `할 일을 관리한다. ${en.S.fold.fromDescription}`, 'no summary: the description\'s first sentence, marked so');
  assert.equal(said.querySelector('.src').getAttribute('title'), en.S.fold.fromDescriptionTitle);
  const facts = root.querySelectorAll('.nodefacts button.fact');
  assert.deepEqual(facts.map((b) => [b.dataset.tab, b.textContent]), [['content', en.S.fold.sections(2)], ['links', en.S.fold.links(2, 2)],
    ['impact', en.S.fold.impact(1)], ['refs', en.S.fold.refs(1)]]);
  await facts[1].click();
  assert.equal(panel.tab, 'links');
  assert.equal(root.querySelector('#tab-links').getAttribute('aria-selected'), 'true');
  assert.equal(root.querySelectorAll('.pane p.summary').length, 0, 'the content tab no longer repeats a summary');

  const summarised = await nodePanel(t, nodePayload({ summary: '요약 한 줄' }));
  assert.equal(summarised.root.querySelector('p.nodesum').textContent, '요약 한 줄');
  assert.equal(summarised.root.querySelector('p.nodesum .src'), null);
  const bare = await nodePanel(t, nodePayload({ content: { owner: 'ops' } }));
  assert.equal(bare.root.querySelector('p.nodesum'), null, 'neither: no line');
});

test('a Node with design lag gets one warning badge naming the terms; none without', () => {
  installDom();
  assert.deepEqual(lagBadge(undefined), []);
  assert.deepEqual(lagBadge({ status: 'off', terms: [] }), []);
  for (const table of [en.S, ko.S]) assert.equal(typeof table.verify.lagSaid('a, b'), 'string');
  const [badge] = lagBadge({ status: 'checked', terms: ['CREATED', 'manager_id'] });
  assert.equal(badge.dataset.verify, 'lag');
  assert.equal(badge.className, 'badge plain warn');
  assert.ok(badge.textContent.endsWith(': CREATED, manager_id'));
  assert.match(badge.getAttribute('title'), /x-notInCode/);
});

test('the two head badges say what was recorded of the Node, and only a gap warns', async (t) => {
  const V = en.S.verify;
  const badges = (verification) => verificationBadges(verification).map((b) => [b.dataset.verify, b.className, b.textContent]);
  assert.deepEqual(verificationBadges(undefined), [], 'an answer without the records shows no badge rather than a guess');
  assert.deepEqual(badges({ content: { state: 'none' }, implementation: { state: 'not_expected', gaps: [] } }),
    [['content', 'badge plain muted', V.content.none], ['code', 'badge plain muted', V.code.not_expected]]);
  const confirmed = { content: { state: 'reviewed', reviewId: 'ir_1', changeSetId: 'chg_1', nodeRevision: 2 },
    implementation: { state: 'confirmed', gaps: [], files: 1, staleFiles: 0, run: { id: 'tr_1', outcome: 'passed', freshness: 'current' } } };
  assert.deepEqual(badges(confirmed), [['content', 'badge plain ok', V.content.reviewed], ['code', 'badge plain ok', V.code.confirmed]]);
  const [review, code] = verificationBadges(confirmed);
  assert.equal(review.getAttribute('title'), `${V.review('ir_1', 'chg_1', 2)} ${V.basis}`, 'the tooltip names the record and keeps what Inspan checks');
  assert.ok(code.getAttribute('title').startsWith(V.confirmed(1, 'tr_1')));
  const gaps = { content: { state: 'outdated', reviewId: 'ir_1', changeSetId: 'chg_1', nodeRevision: 1 },
    implementation: { state: 'stale_observation', gaps: ['stale_observation', 'test_failed'] } };
  assert.deepEqual(badges(gaps), [['content', 'badge plain warn', V.content.outdated], ['code', 'badge plain warn', V.code.stale_observation]]);
  assert.ok(verificationBadges(gaps)[1].getAttribute('title').startsWith(V.gaps(`${V.code.stale_observation}, ${V.code.test_failed}`)));
  assert.equal(badges({ content: { state: 'failed' }, implementation: { state: 'test_failed', gaps: ['test_failed'] } })[1][1], 'badge plain err');

  const payload = nodePayload();
  payload.gui.verification = confirmed;
  const { root } = await nodePanel(t, payload);
  assert.deepEqual(root.querySelectorAll('.nodehead [data-verify]').map((b) => b.textContent), [V.content.reviewed, V.code.confirmed]);
  for (const key of ['content', 'code']) assert.deepEqual(Object.keys(ko.S.verify[key]), Object.keys(V[key]), `ko ${key} labels`);
});

test('content sections fold; what is open stays across tabs, and expand all / collapse all work on them', async (t) => {
  const { panel, root } = await nodePanel(t);
  const sections = () => root.querySelectorAll('.pane details.csec.fold').map((d) => [d.dataset.key, Boolean(d.open)]);
  assert.deepEqual(sections(), [['rules', false], ['scenarios', false]], 'two sections: both closed');
  assert.equal(root.querySelector('.pane p.lead').textContent, '할 일을 관리한다. 둘째 문장.');
  assert.deepEqual(root.querySelectorAll('.pane ul.errors li').map((li) => li.textContent), ['/content/owner: too short'], 'errors stay in sight');
  const info = root.querySelector('.pane details.recinfo');
  assert.equal(Boolean(info.open), false, 'hash, schema and slots fold away');
  assert.match(info.querySelector('summary').textContent, /Record info valid · core\.description/);
  const rules = root.querySelector('details.csec.fold');
  rules.open = true;
  await rules.fire('toggle');
  panel.switchTab('links');
  panel.switchTab('content');
  assert.deepEqual(sections(), [['rules', true], ['scenarios', false]], 'the opened section is still open');
  const all = root.querySelector('.pane h4 button.foldall');
  assert.deepEqual([all.hidden, all.textContent], [false, en.S.fold.expandAll]);
  await all.click();
  assert.deepEqual(sections(), [['rules', true], ['scenarios', true]]);
  assert.equal(root.querySelector('.pane h4 button.foldall').textContent, en.S.fold.collapseAll);
  await root.querySelector('.pane h4 button.foldall').click();
  assert.deepEqual(sections(), [['rules', false], ['scenarios', false]]);
  await root.querySelectorAll('.pane h4 .seg button')[1].click();
  assert.equal(root.querySelector('.pane h4 button.foldall').hidden, true, 'the JSON view has nothing to fold');
  for (const table of [en.S, ko.S]) assert.ok(table.fold.expandAll && table.fold.collapseAll && table.fold.recordInfo);
});

test('links are folded by Edge type; a row unfolds to the neighbour\'s brief and its open button', async (t) => {
  const { panel, root, opened } = await nodePanel(t);
  panel.switchTab('links');
  const groups = root.querySelectorAll('.pane details.lgroup');
  assert.deepEqual(groups.map((g) => [g.dataset.type, g.querySelector('summary').textContent, Boolean(g.open)]),
    [['depends_on', 'depends_on2', true], ['implements', 'implements1', true], ['refines', 'refines1', true]],
    `a card with at most ${LINKS_OPEN} Edges starts open`);
  const head = groups[0].querySelector('button.lhead');
  assert.equal(head.getAttribute('aria-expanded'), 'false');
  const more = root.querySelector(`#${head.getAttribute('aria-controls')}`);
  assert.equal(more.hidden, true);
  await head.click();
  assert.deepEqual([head.getAttribute('aria-expanded'), more.hidden, more.querySelector('p').textContent], ['true', false, 'B 요약.']);
  await more.querySelector('button').click();
  assert.deepEqual(opened, ['n_b']);
  const second = groups[0].querySelectorAll('button.lhead')[1];
  await second.click();
  assert.equal(root.querySelector(`#${second.getAttribute('aria-controls')}`).querySelector('p').textContent, en.S.fold.noBrief);
  assert.equal(groups[2].querySelector('button.lhead'), null, 'an end that is not a readable Node: its ID, nothing to unfold');
  assert.equal(groups[2].querySelector('li code').textContent, 'n_gone');
  // Another tab and back: the unfolded rows stay unfolded.
  groups[1].open = false;
  await groups[1].fire('toggle');
  panel.switchTab('content');
  panel.switchTab('links');
  assert.deepEqual(root.querySelectorAll('.pane button.lhead').map((b) => b.getAttribute('aria-expanded')), ['true', 'true', 'false']);
  assert.deepEqual(root.querySelectorAll('.pane details.lgroup').map((g) => Boolean(g.open)), [true, false, true]);
});

// --- lists the detail answer carries in part: "Show more" and GET /api/nodes/{id}/list -------------------

// A hub as node_detail answers it with a small cap: two of five Edges, one of two reference slots, one of three
// impact candidates; gui.lists counts every row. `page(kind, offset)` is the list route's answer for the rest.
function hubPayload(snapshotHash = 'snap1') {
  const payload = nodePayload();
  const label = (id, key) => ({ id, key, title: `${key} title`, layer: 'L4', type: 'feature', lifecycle: 'draft', revision: 1 });
  payload.result.edges = [{ id: 'e1', from: 'n_b', to: 'n_a', type: 'depends_on', status: 'confirmed' },
    { id: 'e3', from: 'n_a', to: 'n_d', type: 'implements', status: 'confirmed' }];
  payload.result.references.references = [{ entity: 'edge', targetId: 'e1', path: '/to', revision: 1 }];
  payload.result.impact = [{ nodeId: 'n_b', depth: 1, viaEdgeIds: ['e1'] }];
  payload.gui.neighbors = { n_b: label('n_b', 'API-002'), n_d: label('n_d', 'TST-004') };
  payload.gui.snapshotHash = snapshotHash;
  payload.gui.cli.impact = 'inspan impact n_a';
  payload.gui.lists = {
    edges: { total: 5, shown: 2, in: { total: 3, types: { depends_on: 2, refines: 1 } }, out: { total: 2, types: { implements: 2 } } },
    impact: { total: 3, shown: 1 }, references: { total: 2, shown: 1, byEntity: { edge: 2, view: 0, artifact: 0 } },
    views: { total: 0, shown: 0 }, artifacts: { total: 0, shown: 0, bindings: 0 }, suggestedNeighbors: { total: 0, shown: 0 },
  };
  return payload;
}

function hubPage(kind, offset, snapshotHash = 'snap1') {
  const label = (id, key) => ({ id, key, title: `${key} title`, layer: 'L4', type: 'feature', lifecycle: 'draft', revision: 1 });
  const rows = {
    edges: [{ id: 'e5', from: 'n_e', to: 'n_a', type: 'depends_on', status: 'suggested' },
      { id: 'e6', from: 'n_f', to: 'n_a', type: 'refines', status: 'suggested' },
      { id: 'e7', from: 'n_a', to: 'n_g', type: 'implements', status: 'suggested' }],
    impact: [{ nodeId: 'n_e', depth: 2, viaEdgeIds: ['e1', 'e5'] }, { nodeId: 'n_f', depth: 2, viaEdgeIds: ['e1', 'e6'] }],
    references: [{ entity: 'edge', targetId: 'e5', path: '/to', revision: 1 }],
  }[kind];
  return { result: { kind, total: offset + rows.length, offset, limit: 200, rows },
    gui: { neighbors: { n_e: label('n_e', 'API-005'), n_f: label('n_f', 'API-006'), n_g: label('n_g', 'TST-007') },
      ...(kind === 'edges' ? { neighborSummaries: { n_e: 'E 요약.' } } : {}), snapshotHash, cli: `inspan ${kind}` } };
}

test('a working copy takes pages without touching the cached answer, and the counts are of every row', () => {
  const cached = hubPayload();
  const working = workingCopy(cached);
  assert.deepEqual(listFacts(working, 'edges'), { ...cached.gui.lists.edges, total: 5, shown: 2 });
  assert.deepEqual(listFacts(nodePayload(), 'edges'), { total: 4, shown: 4 }, 'an answer without gui.lists carries every row');
  const added = appendPage(working, 'edges', hubPage('edges', 2));
  assert.deepEqual(added.map((e) => e.id), ['e5', 'e6', 'e7']);
  assert.deepEqual(working.result.edges.map((e) => e.id), ['e1', 'e3', 'e5', 'e6', 'e7']);
  assert.deepEqual([listFacts(working, 'edges').shown, listFacts(working, 'edges').total], [5, 5]);
  assert.equal(working.gui.neighbors.n_e.key, 'API-005');
  assert.equal(working.gui.neighborSummaries.n_e, 'E 요약.');
  assert.deepEqual(cached.result.edges.map((e) => e.id), ['e1', 'e3'], 'the cached answer is as the server sent it');
  assert.equal(cached.gui.neighbors.n_e, undefined);
  assert.equal(cached.gui.lists.edges.shown, 2);
  assert.deepEqual(sideGroups([cached.result.edges[0]], { depends_on: 2, refines: 1 }).map((g) => [g.type, g.edges.length, g.total]),
    [['depends_on', 1, 2], ['refines', 0, 1]], 'a type whose Edges are all on later pages is a group with no rows yet');
  assert.deepEqual([rowKey('impact', { nodeId: 'n_b' }), rowKey('references', { entity: 'view', targetId: 'v_1', path: '/x' }), rowKey('edges', { id: 'e1' })],
    ['impact:n_b', 'references:view:v_1:/x', 'edges:e1']);
  assert.deepEqual(DETAIL_LISTS, ['edges', 'impact', 'references', 'views', 'artifacts', 'suggestedNeighbors']);
  assert.equal(DETAIL_ROWS, 200, 'gui_api.DETAIL_ROWS');
});

test('the links tab counts every Edge, appends the next page with Show more, regroups it and puts the keyboard on its first row', async (t) => {
  const fetched = installFetch((url) => hubPage('edges', Number(new URL(url, 'http://x').searchParams.get('offset'))));
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  assert.equal(root.querySelectorAll('.nodefacts button.fact')[1].textContent, en.S.fold.links(3, 2), 'the head counts every Edge');
  panel.switchTab('links');
  const titles = () => root.querySelectorAll('.pane section.card h4 > span').map((s) => s.textContent);
  const groups = () => root.querySelectorAll('.pane details.lgroup').map((g) => [g.dataset.type, g.querySelector('.count').textContent]);
  assert.deepEqual(titles().slice(0, 2), [`${en.S.incoming} 3`, `${en.S.outgoing} 2`]);
  assert.deepEqual(groups(), [['depends_on', '1/2'], ['refines', '0/1'], ['implements', '1/2']]);
  assert.equal(root.querySelectorAll('.pane details.lgroup')[1].querySelector('p.note').textContent, en.S.detailMore.later);
  const more = root.querySelector('.pane button[data-more=edges]');
  assert.equal(more.textContent, en.S.detailMore.label(2, 5));
  more.focus();
  await more.click();
  assert.deepEqual(fetched.asked, ['/api/nodes/n_a/list?kind=edges&offset=2']);
  assert.deepEqual(groups(), [['depends_on', '2'], ['refines', '1'], ['implements', '2']], 'the merged Edges are grouped again');
  assert.equal(root.querySelector('.pane button[data-more=edges]'), null, 'every Edge is there: no button');
  assert.equal(document.activeElement.dataset.row, 'edges:e5', 'the keyboard goes on from the first new row');
  assert.equal(document.activeElement.closest('details').open, true, 'in a group that is open');
  assert.deepEqual(titles().slice(0, 2), [`${en.S.incoming} 3`, `${en.S.outgoing} 2`]);
  await document.activeElement.click();
  assert.equal(root.querySelector('.pane .lmore p').textContent, 'E 요약.', 'the brief came with the page');
  // The cached answer keeps the first page; another tab and back keeps the appended rows of the Node on screen.
  assert.equal(panel.cache.get('n_a').result.edges.length, 2);
  panel.switchTab('content');
  panel.switchTab('links');
  assert.equal(root.querySelectorAll('.pane .lrow').length, 5);
  // Another Node, then this one again from the cache: its first page only.
  await panel.show('n_z', null, async () => nodePayload({ id: 'n_z', key: 'FEAT-099' }));
  await panel.show('n_a', 'links');
  assert.equal(root.querySelectorAll('.pane .lrow').length, 2, 'opening another Node dropped the appended page');
  assert.ok(root.querySelector('.pane button[data-more=edges]'));
});

test('Show more is off while its page loads, and a failure offers Try again for that same page', async (t) => {
  let gate = null;
  let fail = true;
  const fetched = installFetch(async (url) => {
    await new Promise((resolve) => { gate = resolve; });
    if (fail) throw new Error('connection reset');
    return hubPage('references', Number(new URL(url, 'http://x').searchParams.get('offset')));
  });
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  panel.switchTab('refs');
  assert.equal(root.querySelector('.pane section.card h4 > span').textContent, `${en.S.referenceSlots} 2`, 'the title counts every slot');
  const more = root.querySelector('.pane button[data-more=references]');
  more.focus();
  const clicked = more.click();
  await settled();
  assert.deepEqual([more.disabled, more.textContent], [true, en.S.status.loading]);
  gate();
  await clicked;
  assert.deepEqual([more.disabled, more.textContent], [false, en.S.detailMore.label(1, 2)]);
  assert.ok(root.querySelector('.pane .morefail .error'), 'the error is shown under the button');
  const retry = root.querySelector('.pane .morefail button.retry');
  assert.equal(document.activeElement, retry);
  fail = false;
  const again = retry.click();
  await settled();
  gate();
  await again;
  assert.deepEqual(fetched.asked, ['/api/nodes/n_a/list?kind=references&offset=1', '/api/nodes/n_a/list?kind=references&offset=1'], 'the same page');
  assert.equal(root.querySelectorAll('.pane tbody tr').length, 2);
  assert.equal(root.querySelector('.pane .morefail'), null);
  assert.equal(document.activeElement.dataset.row, 'references:edge:e5:/to');
});

// The tab is drawn again while a page loads: by another tab and back, or by another list of the tab whose page
// came first. The list's new "Show more" stays off until its page comes, so the same page is never appended twice.
test('a list drawn again while its page loads keeps Show more off: each page is appended once', async (t) => {
  const gates = [];
  const fetched = installFetch(async (url) => {
    const kind = new URL(url, 'http://x').searchParams.get('kind');
    await new Promise((resolve) => { gates.push(resolve); });
    if (kind === 'views') return { result: { kind, total: 1, offset: 0, limit: 200, rows: [{ id: 'v_1', title: 'Hub view' }] }, gui: { neighbors: {}, snapshotHash: 'snap1' } };
    return hubPage(kind, Number(new URL(url, 'http://x').searchParams.get('offset')));
  });
  t.after(fetched.remove);
  const payload = hubPayload();
  payload.gui.lists.views = { total: 1, shown: 0 };
  const { panel, root } = await nodePanel(t, payload);
  panel.switchTab('refs');
  const more = (kind) => root.querySelector(`.pane button[data-more=${kind}]`);
  const refs = more('references').click();
  await settled();
  panel.switchTab('content');
  panel.switchTab('refs');
  assert.deepEqual([more('references').disabled, more('references').textContent], [true, en.S.status.loading], 'drawn again: still loading');
  await more('references').click();
  const views = more('views').click();
  await settled();
  gates[0]();
  await refs;
  assert.deepEqual([more('views').disabled, more('views').textContent], [true, en.S.status.loading], 'the other list came first: views still loading');
  await more('views').click();
  gates[1]();
  await views;
  await settled();
  assert.deepEqual(fetched.asked, ['/api/nodes/n_a/list?kind=references&offset=1', '/api/nodes/n_a/list?kind=views&offset=0'], 'one request a page');
  assert.deepEqual(panel.payload.result.references.references.map((r) => r.targetId), ['e1', 'e5']);
  assert.deepEqual(panel.payload.result.views.map((v) => v.id), ['v_1']);
  assert.deepEqual([listFacts(panel.payload, 'references'), listFacts(panel.payload, 'views')].map((f) => [f.shown, f.total]), [[2, 2], [1, 1]]);
  assert.equal(root.querySelectorAll('.pane [data-row="views:v_1"]').length, 1);
  assert.equal(more('references'), null);
  assert.equal(more('views'), null);
});

test('a page that does not start at the rows held now is dropped', async (t) => {
  const fetched = installFetch(() => hubPage('edges', 5));
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  panel.switchTab('links');
  await root.querySelector('.pane button[data-more=edges]').click();
  assert.deepEqual(panel.payload.result.edges.map((e) => e.id), ['e1', 'e3']);
  assert.equal(root.querySelector('.pane button[data-more=edges]').textContent, en.S.detailMore.label(2, 5), 'Show more is on again');
});

test('a page of another model is not appended: the Node is read again', async (t) => {
  const fetched = installFetch(() => hubPage('edges', 2, 'snap2'));
  t.after(fetched.remove);
  const dom = installDom();
  t.after(dom.remove);
  const answers = [hubPayload('snap1'), hubPayload('snap2')];
  answers[1].result.node.title = 'Read again';
  let reads = 0;
  const panel = new DetailPanel(dom.el('div'), { onNavigate() {}, toast() {} });
  await panel.show('n_a', 'links', async () => answers[reads++]);
  await panel.root.querySelector('.pane button[data-more=edges]').click();
  await settled();
  assert.equal(reads, 2, 'the detail was read again');
  assert.equal(panel.root.querySelector('.nodehead h2').textContent, 'Read again');
  assert.deepEqual(panel.payload.result.edges.map((e) => e.id), ['e1', 'e3'], 'no row of the other model');
  assert.equal(panel.tab, 'links');
});

test('the impact tab pages the narrowed answer of a changedPath through the list route', async (t) => {
  const fetched = installFetch((url) => {
    if (url.includes('/impact')) {
      return { result: [{ nodeId: 'n_b', depth: 1, viaEdgeIds: ['e1'] }],
        gui: { neighbors: hubPage('impact', 0).gui.neighbors, cli: 'inspan impact n_a --changed-path /content', lists: { impact: { total: 3, shown: 1 } }, snapshotHash: 'snap1' } };
    }
    return hubPage('impact', 1);
  });
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  panel.switchTab('impact');
  assert.equal(root.querySelector('.pane section.card h4 > span').textContent, `${en.S.tabs.impact} 3`);
  const input = root.querySelector('.pane form input');
  input.value = '/content';
  await root.querySelector('.pane form').fire('submit');
  const more = root.querySelector('.pane button[data-more=impact]');
  assert.equal(more.textContent, en.S.detailMore.label(1, 3));
  more.focus();
  await more.click();
  assert.equal(fetched.asked[1], '/api/nodes/n_a/list?kind=impact&offset=1&changedPath=%2Fcontent');
  assert.equal(root.querySelectorAll('.pane tbody tr').length, 3);
  assert.equal(root.querySelector('.pane form input').value, '/content', 'the narrowed answer stays drawn');
  assert.equal(document.activeElement.dataset.row, 'impact:n_e');
  assert.equal(panel.payload.result.impact.length, 1, 'the narrowed pages are not the detail answer\'s');
});

test('a page that comes after the person moved to another tab is kept, and that tab is not drawn again', async (t) => {
  let gate = null;
  const fetched = installFetch(async (url) => {
    await new Promise((resolve) => { gate = resolve; });
    return hubPage('references', Number(new URL(url, 'http://x').searchParams.get('offset')));
  });
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  panel.switchTab('refs');
  const before = listFacts(panel.payload, 'references').shown;
  const clicked = root.querySelector('.pane button[data-more=references]').click();
  await settled();
  panel.switchTab('impact');
  const input = root.querySelector('.pane form input');
  input.value = '/content/rules';
  input.focus();
  gate();
  await clicked;
  await settled();
  assert.equal(root.querySelector('.pane form input'), input, 'the impact tab was not drawn again');
  assert.equal(input.value, '/content/rules');
  assert.equal(document.activeElement, input, 'the keyboard stays where the person is typing');
  const after = listFacts(panel.payload, 'references').shown;
  assert.ok(after > before, 'the page is kept');
  panel.switchTab('refs');
  assert.ok(root.querySelector('.pane button[data-more=references]') === null || after < listFacts(panel.payload, 'references').total,
    'and drawn when the tab comes back');
});

test('a page of the impact list keeps what is typed in the changedPath field of the same tab, and the keyboard there', async (t) => {
  let gate = null;
  const fetched = installFetch(async (url) => {
    await new Promise((resolve) => { gate = resolve; });
    return hubPage('impact', Number(new URL(url, 'http://x').searchParams.get('offset')));
  });
  t.after(fetched.remove);
  const { panel, root } = await nodePanel(t, hubPayload());
  panel.switchTab('impact');
  const clicked = root.querySelector('.pane button[data-more=impact]').click();
  await settled();
  const input = root.querySelector('.pane form input');
  input.value = '/content/rules';
  input.focus();
  gate();
  await clicked;
  await settled();
  const now = root.querySelector('.pane form input');
  assert.equal(now.value, '/content/rules', 'the typed paths stay');
  assert.equal(document.activeElement, now, 'and so does the keyboard');
  assert.equal(listFacts(panel.payload, 'impact').shown, 3, 'the page is appended');
});
