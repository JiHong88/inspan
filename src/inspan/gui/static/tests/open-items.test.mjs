// The open-items card (open-items.mjs OpenItemsCard): GET /api/open-items, drawn as the server answered it, in the
// two groups of open_items.owner. "For you" rows copy their one-line command; "For the AI" rows copy a request for
// the host AI in the page's language, and the group head one for all of it. Each group draws the first rows the
// server sent and "All N ›" pages through it (?who=&offset=). Home and the Overview draw the same card.
import assert from 'node:assert/strict';
import test from 'node:test';

import { ApiError } from '../api.mjs';
import { HomeScreen } from '../find.mjs';
import { OPEN_ITEMS, OWNERS, OpenItemsCard, WORK_PAGE, WORK_ROWS, askText, workHow, workTarget } from '../open-items.mjs';
import { OverviewScreen } from '../overview.mjs';
import { S } from '../i18n.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';
import { installDom, settled } from './fake-dom.mjs';

const CLI = "inspan open-items --project '/work/app'";
const GATE = "inspan open-items --fail-on any --project '/work/app'";
const RECORD = (chg, node) => `inspan impact-review record --change-set ${chg} --node ${node} --disposition '<disposition>' --reason '<why>' --actor '<your name>' --actor-kind '<human|agent>' --evidence '<what you checked>' '<what it showed>' --project '/work/app'`;

// Rows as gui_api.work_row makes them: the item's fields, its category, and a human's one command.
const HUMAN = [
  { category: 'unreviewed', changeSetId: 'chg_b', nodeId: 'n_ux', key: 'UX-1', state: 'unreviewed', command: RECORD('chg_b', 'n_ux') },
  { category: 'stale', changeSetId: 'chg_a', nodeId: 'n_api', key: null, state: 'stale', command: RECORD('chg_a', 'n_api') },
  { category: 'edges', edgeId: 'e_1', type: 'depends_on', from: 'n_ux', to: 'n_api', fromKey: 'UX-1', toKey: null, command: "inspan edge e_1 --project '/work/app'" },
];
const AI = [
  { category: 'stale', changeSetId: 'chg_a', nodeId: 'n_db', key: 'DB-1', state: 'current', implementationFreshness: 'stale' },
  { category: 'code', artifactId: 'a_1', path: 'src/a.py', state: 'changed' },
  { category: 'implementation', path: 'src/new.py', kind: 'unregistered_change', artifactId: null, changeSetId: 'chg_b' },
  { category: 'implementation', changeSetId: 'chg_c', errorKinds: { node_without_code: 1 } },
];

// What /api/open-items answers (gui_api.open_items_payload): the report without its items, and the two groups.
function answer({ implementation = 'checked', human = HUMAN, ai = AI, totals = {} } = {}) {
  const categories = Object.fromEntries(OPEN_ITEMS.map((name) => [name, { status: 'checked' }]));
  categories.coverage = { status: 'off', items: [] }; // not a managed project: count 0, never "not checked"
  if (implementation !== 'checked') {
    categories.implementation = { status: 'not_checked', reason: 'NOT_GIT_WORKTREE', message: 'project is not in a Git worktree' };
    ai = ai.filter((row) => row.category !== 'implementation'); // a category not checked has no items
  }
  const all = [...human, ...ai];
  const counts = Object.fromEntries(OPEN_ITEMS.map((name) => [name, categories[name].status === 'not_checked' ? null : all.filter((row) => row.category === name).length]));
  counts.total = Object.values(counts).reduce((sum, n) => sum + (n || 0), 0);
  const status = counts.total ? 'open' : Object.values(counts).includes(null) ? 'not_checked' : 'clear';
  const group = (rows, who) => ({ total: totals[who] ?? rows.length, offset: 0, rows: rows.slice(0, WORK_ROWS) });
  return { result: { kind: 'open_items', status, counts, owners: { human: human.length, ai: ai.length }, categories,
    work: { human: group(human, 'human'), ai: group(ai, 'ai') } }, gui: { cli: CLI, failOnAny: GATE } };
}

function server(answers) {
  const asked = [];
  return { asked, request: async (path, options = {}) => {
    asked.push(options.params ? `${path}?${new URLSearchParams(options.params)}` : path);
    const next = typeof answers === 'function' ? answers(path, options) : answers.shift();
    if (next instanceof Error) throw next;
    return next;
  } };
}

function clipboard(t) {
  const copied = [];
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (text) => { copied.push(text); } } }, configurable: true });
  t.after(() => { delete globalThis.navigator; });
  return copied;
}

const groupOf = (box, who) => box.querySelector(`section.wk-group[data-who=${who}]`);
const rowsOf = (box, who) => groupOf(box, who).querySelectorAll('li.wk-row');

test('unread activity does not look like unfinished work; important decisions stay visible and history only reads', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const first = answer({ human: [], ai: [] });
  const important = { category: 'decisions', decisionId: 'chg_limit#approval', kind: 'approval', decidedBy: 'ai:codex',
    state: 'standing', notificationPriority: 'attention', important: true, irreversible: true, reasonPreview: 'Confirmed requested policy change',
    importantChangesPreview: '100000 → 120000', command: 'inspan decisions --format text' };
  first.result.status = 'open';
  first.result.counts.decisions = first.result.counts.total = 105;
  first.result.activity = { status: 'clear', total: 0, owners: { human: 0, ai: 0 }, notChecked: [] };
  first.result.notifications = { status: 'checked', total: 105, attention: 1, routine: 104 };
  first.result.notificationItems = { total: 1, listed: 1, offset: 0, rows: [important] };
  const history = structuredClone(first);
  history.result.work.human = { total: 105, listed: 105, offset: 0, category: 'decisions', rows: [important,
    { ...important, decisionId: 'obs_1', kind: 'observation', important: false, notificationPriority: 'routine' }] };
  const srv = server([first, history]);
  const card = new OpenItemsCard({ request: srv.request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  assert.equal(box.querySelector('h4 .sub').textContent, S.find.open.total('clear', 0, 0));
  assert.equal(rowsOf(box, 'human').length, 0);
  assert.equal(rowsOf(box, 'ai').length, 0);
  assert.match(box.querySelector('.wk-notifications').textContent, /100000 → 120000/);
  assert.match(box.querySelector('.wk-notifications').textContent, /Confirmed requested policy change/);
  assert.ok(box.querySelector('.wk-notifications').textContent.includes(S.find.open.irreversible));
  assert.equal(box.querySelectorAll('.wk-notifications li.wk-row').length, 1);
  await box.querySelector('button[data-act=history]').click();
  await settled();
  assert.deepEqual(srv.asked, ['/api/open-items', '/api/open-items?who=human&category=decisions&offset=0']);
  assert.equal(rowsOf(box, 'human').length, 0, 'history does not replace the work group');
  assert.equal(box.querySelectorAll('.wk-notifications li.wk-row').length, 2);
  assert.match(box.querySelector('.wk-notifications').textContent, /105/);
  await box.querySelector('.wk-notifications button[data-act=first]').click();
  assert.equal(box.querySelectorAll('.wk-notifications li.wk-row').length, 1);
  assert.equal(srv.asked.length, 2, 'reading and returning writes nothing');
});

test('unreadable notification history is explicitly unknown even with clear work', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const payload = answer({ human: [], ai: [] });
  payload.result.activity = { status: 'clear', total: 0, notChecked: [] };
  payload.result.notifications = { status: 'not_checked', total: null, attention: null, routine: null };
  const card = new OpenItemsCard({ request: server([payload]).request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  assert.equal(box.querySelector('h4 .sub').textContent, S.find.open.total('clear', 0, 0));
  assert.match(box.querySelector('.wk-notifications').textContent, /could not be checked/);
});

test('the card shows two groups: the judgements with their one-line command, and the AI\'s work with a request to copy', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const copied = clipboard(t);
  const toasts = [];
  const srv = server([answer()]);
  const card = new OpenItemsCard({ request: srv.request, onCopied: (words) => toasts.push(words) });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  assert.deepEqual(srv.asked, ['/api/open-items']);
  assert.deepEqual(box.querySelectorAll('section.wk-group').map((group) => group.dataset.who), OWNERS);
  assert.equal(groupOf(box, 'human').querySelector('h5').textContent, `${S.find.open.group.human} 3`);
  assert.equal(groupOf(box, 'ai').querySelector('h5').textContent, `${S.find.open.group.ai} 4`);
  // For you: each row copies its one command, shown without its --project as every command of the page.
  const human = rowsOf(box, 'human');
  assert.deepEqual(human.map((row) => row.dataset.category), ['unreviewed', 'stale', 'edges']);
  assert.equal(human[0].querySelector('.wk-tag').textContent, S.find.open.tag.unreviewed);
  assert.equal(human[0].querySelector('.wk-what').textContent, 'UX-1 n_ux · chg_b');
  assert.equal(human[0].querySelector('button.cli').textContent, "inspan impact-review record --change-set chg_b --node n_ux --disposition '<disposition>' --reason '<why>' --actor '<your name>' --actor-kind '<human|agent>' --evidence '<what you checked>' '<what it showed>'");
  assert.equal(human[2].querySelector('.wk-what').textContent, 'UX-1 → n_api · depends_on');
  assert.equal(human[2].querySelector('button[data-act=review]'), null, 'no Review tab was given: the command alone');
  assert.equal(groupOf(box, 'human').querySelectorAll('button.ask').length, 0, 'a judgement is not handed to the AI');
  // For the AI: no command, a request in one sentence that names the item, with the project's command.
  const ai = rowsOf(box, 'ai');
  assert.equal(groupOf(box, 'ai').querySelectorAll('li button.cli').length, 0);
  assert.deepEqual(ai.map((row) => row.querySelector('button.ask').title), AI.map((row) => askText(CLI, row)));
  assert.ok(ai[1].querySelector('button.ask').title.startsWith(`Handle this item of ${CLI}: ${S.find.open.name.code} src/a.py.`));
  await ai[1].querySelector('button.ask').click();
  await settled();
  assert.deepEqual(copied, [askText(CLI, AI[1])]);
  const all = groupOf(box, 'ai').querySelector('.wk-head button.ask');
  assert.equal(all.textContent, S.find.open.copyAskAll);
  await all.click();
  await settled();
  assert.equal(copied[1], S.find.open.askAll(CLI, 4));
  assert.deepEqual(toasts, [S.copied, S.copied]);
  for (const text of copied) assert.doesNotMatch(text, /--approve|inspan approve|apply .*--approve/, 'the AI is never asked to approve or apply');
  // Every category was checked: no line says otherwise. The card's command and the CI gate's close it.
  assert.equal(box.querySelector('.wk-unchecked'), null);
  assert.equal(box.querySelector('h4 .sub').textContent, S.find.open.total('open', 7, 0));
  assert.equal(box.querySelector('h4 button.cli').textContent, 'inspan open-items');
  assert.equal(box.querySelector('.hm-open-ci button.cli').textContent, 'inspan open-items --fail-on any');
  assert.equal(box.querySelectorAll('p.allrow').length, 0, 'every row is drawn: no "All N"');
});

test('a hand-edited generated document the person decides copies the request that carries it into the Nodes, then the overwrite', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const copied = clipboard(t);
  const doc = { category: 'docs', path: 'docs/flow.md', artifactId: 'a_1', viewId: 'v_flow', nodeIds: ['n_a'], state: 'edited', owner: 'human',
    diff: 'git diff -- docs/flow.md', command: "inspan render --doc docs/flow.md --reason '<why>' --project '/work/app'" };
  const card = new OpenItemsCard({ request: server([answer({ human: [doc], ai: [] })]).request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  const [row] = rowsOf(box, 'human');
  assert.equal(row.querySelector('button.cli').textContent, "inspan render --doc docs/flow.md --reason '<why>'");
  await row.querySelector('button.ask').click();
  await settled();
  assert.deepEqual(copied, [askText(CLI, doc)]);
  assert.ok(copied[0].includes(S.find.open.how.carry) && /git diff/.test(copied[0]));
});

test('what each AI row asks for follows its kind of item', () => {
  assert.deepEqual(AI.map(workHow), ['recheck', 'observe', 'register', 'check']);
  assert.equal(workHow({ category: 'stale', state: 'unreadable', changeSetId: 'chg_x' }), 'unreadable');
  assert.equal(workTarget({ category: 'stale', state: 'unreadable', changeSetId: 'chg_x' }), 'chg_x');
  // A value marked important a session kept: the row names the person's choice (and copies their keep line).
  assert.equal(workTarget({ category: 'important', choice: 'FEAT-1 /content/limit: keep 1000 ("as decided") or change it to 5000' }),
    'FEAT-1 /content/limit: keep 1000 ("as decided") or change it to 5000');
  assert.equal(workHow({ category: 'implementation', kind: 'stale_observation', path: 'src/a.py' }), 'observe');
  assert.equal(workTarget(AI[3]), 'chg_c');
  // The coverage of a managed project: a file to register, a registered file to bind, or a Node to bind (checked by
  // its newest ChangeSet).
  const unmanaged = { category: 'coverage', kind: 'unmanaged_file', path: 'src/new.py', role: 'source' };
  const loose = { category: 'coverage', kind: 'unbound_file', path: 'src/loose.py', role: 'source', artifactId: 'a_loose' };
  assert.deepEqual([workHow(loose), workTarget(loose)], ['bind', 'src/loose.py']);
  assert.deepEqual([workHow({ ...loose, category: 'implementation' }), workTarget({ ...loose, category: 'implementation' })], ['bind', 'src/loose.py']);
  const unbound = { category: 'coverage', kind: 'node_without_code', nodeId: 'n_api', key: 'API-1', changeSetId: 'chg_d', suggestedOnly: true };
  assert.deepEqual([unmanaged, unbound, { ...unbound, kind: 'spec_without_test_code' }].map(workHow), ['register', 'check', 'check']);
  assert.deepEqual([unmanaged, unbound, { ...unbound, key: null, changeSetId: null }].map(workTarget), ['src/new.py', 'API-1 n_api · chg_d', 'n_api']);
  // A rule check hit: the file, the rule and the check; fix the line or propose a deviates binding.
  const hit = { category: 'rules', kind: 'rule_hit', path: 'src/Home.tsx', nodeId: 'n_eng', key: 'ENG-016', checkId: 'hangul-literal' };
  assert.deepEqual([workHow(hit), workTarget(hit)], ['rule', 'src/Home.tsx · ENG-016 hangul-literal']);
  const edited = { category: 'edits', path: 'model/nodes/n_a.json', key: 'DOM-1', owner: 'human' };
  assert.deepEqual([workHow(edited), workTarget(edited)], ['repair', 'model/nodes/n_a.json · DOM-1']);
  assert.equal(workTarget({ ...edited, key: undefined }), 'model/nodes/n_a.json');
  // A prepared change nobody applied: the AI applies one approved or needing no approval.
  const prepared = { category: 'pending', path: 'design/t10.prepared.json', summary: 't10: keep tag case', state: 'approved', owner: 'ai' };
  assert.deepEqual([workHow(prepared), workTarget(prepared)], ['apply', 'design/t10.prepared.json · t10: keep tag case']);
  // An AI decision the person has not acknowledged (read-only), and a person's item the AI decides under AI decision mode.
  assert.equal(workTarget({ category: 'decisions', decisionId: 'chg_x#approval', kind: 'approval', decidedBy: 'ai:loop', owner: 'human' }), 'chg_x#approval · approval · ai:loop');
  assert.equal(workHow({ category: 'conflicts', state: 'open', aiDecision: true, owner: 'ai' }), 'aiDecide');
  const failing = { category: 'tests', nodeId: 'n_feat_012', key: 'FEAT-012', runId: 'tr_1', outcome: 'failed', regression: true, owner: 'ai' };
  assert.deepEqual([workHow(failing), workTarget(failing)], ['fix', 'FEAT-012 n_feat_012 · tr_1 · regression']);
  assert.equal(workTarget({ ...failing, regression: false }), 'FEAT-012 n_feat_012 · tr_1');
  const unguarded = { category: 'unguarded', kind: 'unguarded_rule', nodeId: 'n_dom_002', key: 'DOM-002', type: 'domain_rule', owner: 'ai' };
  assert.deepEqual([workHow(unguarded), workTarget(unguarded)], ['guard', 'DOM-002 n_dom_002 · domain_rule']);
  const lag = { category: 'lag', nodeId: 'n_dom_002', key: 'DOM-002', layer: 'L1', owner: 'ai',
    terms: [{ term: 'CREATED', lastSeenAnchor: 'a'.repeat(40), lastSeenPaths: ['src/a.py'] }, { term: 'manager_id', lastSeenAnchor: 'a'.repeat(40), lastSeenPaths: [] }] };
  assert.deepEqual([workHow(lag), workTarget(lag)], ['revise', 'DOM-002 n_dom_002 · CREATED, manager_id']);
  assert.match(askText('inspan open-items', lag), /x-notInCode/);
  assert.equal(OPEN_ITEMS[OPEN_ITEMS.indexOf('code') + 1], 'lag', 'open_items.CATEGORIES order');
  assert.equal(OPEN_ITEMS[OPEN_ITEMS.indexOf('lag') + 1], 'docs', 'open_items.CATEGORIES order');
  // A generated document that is not its View's rendering: rendered again, a hand edit carried into the Nodes first.
  const doc = { category: 'docs', path: 'docs/flow.md', artifactId: 'a_1', viewId: 'v_flow', nodeIds: ['n_a'], state: 'stale', owner: 'ai' };
  assert.deepEqual([workHow(doc), workTarget(doc)], ['render', 'docs/flow.md · out of date']);
  assert.deepEqual([workHow({ ...doc, state: 'edited', owner: 'human' }), workTarget({ ...doc, state: 'edited' })], ['carry', 'docs/flow.md · edited by hand']);
  // Under the AI decider the edited row is the AI's with aiDecision: it carries the edit, never the generic aiDecide text.
  assert.equal(workHow({ ...doc, state: 'edited', aiDecision: true }), 'carryDecide');
  assert.deepEqual(['invalid', 'orphan', 'missing', 'unwritten', 'unrecorded'].map((state) => workHow({ ...doc, state })),
    ['fixDoc', 'fixDoc', 'render', 'render', 'render']);
  assert.match(askText('inspan open-items', { ...doc, state: 'edited' }), /git diff/);
  for (const table of [en.S, ko.S]) {
    const O = table.find.open;
    assert.deepEqual(Object.keys(O.how).sort(), ['aiDecide', 'answer', 'apply', 'bind', 'carry', 'carryDecide', 'check', 'decide', 'edge', 'fix', 'fixDoc', 'guard', 'migration', 'observe', 'recheck', 'register', 'relink', 'render', 'repair', 'review', 'revise', 'rewrite', 'rule', 'scan', 'settle', 'unreadable']);
    assert.deepEqual(Object.keys(O.docState), ['invalid', 'orphan', 'missing', 'unrecorded', 'stale', 'unwritten', 'edited'], 'generated_docs.STATES without current');
    assert.equal(typeof O.unclear, 'string');
    assert.doesNotMatch(O.unclear, /--approve|inspan approve/);
    assert.deepEqual(Object.keys(O.group), OWNERS);
    assert.deepEqual(Object.keys(O.tag), OPEN_ITEMS);
    for (const text of [...Object.values(O.how), O.askAll(CLI, 3)]) assert.doesNotMatch(text, /--approve|inspan approve/, text);
  }
  assert.ok(ko.S.find.open.ask(CLI, '관찰 src/a.py', ko.S.find.open.how.observe).startsWith(`${CLI}에 나오는 관찰 src/a.py을(를) 처리해 줘: `));
});

test('a judgement in the AI group (a balanced or autonomous layer) asks the AI to judge it, and to ask first under balanced', () => {
  const O = S.find.open;
  const balanced = { category: 'unreviewed', changeSetId: 'chg_b', nodeId: 'n_ux', key: 'UX-1', state: 'unreviewed', approvalMode: 'balanced', askWhenUnclear: true };
  const autonomous = { ...balanced, state: 'stale', approvalMode: 'autonomous', askWhenUnclear: false };
  const edge = { category: 'edges', edgeId: 'e_1', type: 'depends_on', from: 'n_ux', to: 'n_api', fromKey: 'UX-1', toKey: null, approvalMode: 'balanced', askWhenUnclear: true };
  assert.deepEqual([balanced, autonomous, edge].map(workHow), ['review', 'review', 'edge']);
  assert.ok(askText(CLI, balanced).includes(O.how.review + O.unclear), 'balanced: judge, and ask when unclear');
  assert.ok(askText(CLI, edge).includes(O.how.edge + O.unclear));
  assert.ok(askText(CLI, autonomous).includes(O.how.review) && !askText(CLI, autonomous).includes(O.unclear), 'autonomous: judge');
});

test('only a clear answer says nothing is open: a category not checked is said beside a total of 0', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const srv = server([answer({ implementation: 'not_checked', human: [], ai: [] }), answer({ human: [], ai: [] })]);
  const card = new OpenItemsCard({ request: srv.request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  const sub = () => box.querySelector('h4 .sub').textContent;
  assert.equal(sub(), S.find.open.total('not_checked', 0, 1));
  assert.equal(sub(), '0 open items · 1 not checked');
  assert.deepEqual(OWNERS.map((who) => groupOf(box, who).querySelectorAll('p.note')[1].textContent), [S.find.open.none.human, S.find.open.none.ai]);
  // A category not checked is said under the groups, with the server's reason.
  assert.equal(box.querySelector('.wk-unchecked').textContent, S.find.open.uncheckedLine(`${S.find.open.name.implementation} (NOT_GIT_WORKTREE)`));
  assert.equal(groupOf(box, 'ai').querySelector('.wk-head button.ask'), null, 'nothing to hand over');
  await card.read();
  assert.equal(sub(), 'nothing open');
  assert.equal(box.querySelector('.wk-unchecked'), null, 'a category that is off (coverage here) is not one left unchecked');
});

test('a model the server refuses, or a read that failed, is said in the card; a read made again draws the new answer', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const srv = server([{ result: null, gui: { cli: CLI, unavailable: { code: 'INVALID_MODEL', message: 'structural validation failed' } } },
    new ApiError(500, 'STORE_ERROR', 'cannot read'), answer()]);
  const card = new OpenItemsCard({ request: srv.request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  assert.match(box.textContent, new RegExp(S.find.open.unavailable));
  assert.equal(box.querySelector('.error').dataset.code, 'INVALID_MODEL');
  assert.equal(box.querySelectorAll('li.wk-row').length, 0);
  await card.read();
  assert.equal(card.state, 'failed');
  assert.match(box.textContent, new RegExp(S.find.open.failed));
  await card.read();
  assert.equal(box.querySelectorAll('li.wk-row').length, HUMAN.length + AI.length);
  assert.equal(srv.asked.length, 3);
});

test('a group draws the first rows the server sent; "All N ›" pages through the whole group, and back', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const many = Array.from({ length: 120 }, (_, i) => ({ category: 'code', artifactId: `a_${i}`, path: `src/f${String(i).padStart(3, '0')}.py`, state: 'unobserved' }));
  const srv = server((path, { params }) => {
    if (!params) return answer({ ai: many, totals: { ai: 120 } });
    const { who, offset } = params;
    return { result: { work: { [who]: { total: 120, offset, rows: many.slice(offset, offset + WORK_PAGE) } } }, gui: { cli: CLI } };
  });
  const card = new OpenItemsCard({ request: srv.request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  assert.equal(rowsOf(box, 'ai').length, WORK_ROWS, 'ten rows whatever the group holds');
  const all = groupOf(box, 'ai').querySelector('button[data-act=all]');
  assert.equal(all.textContent, S.find.open.all(120));
  assert.equal(all.getAttribute('aria-label'), S.find.open.allName(120, S.find.open.group.ai));
  assert.equal(groupOf(box, 'human').querySelector('button[data-act=all]'), null, 'a group with every row drawn has none');
  await card.page('ai', 0);
  assert.deepEqual(srv.asked.slice(1), ['/api/open-items?who=ai&offset=0']);
  assert.equal(rowsOf(box, 'ai').length, WORK_PAGE);
  assert.equal(groupOf(box, 'ai').querySelector('.wk-pager .note').textContent.trim(), S.find.open.range(1, 50, 120));
  assert.equal(groupOf(box, 'ai').querySelector('button[data-act=prev]'), null);
  await card.page('ai', 100);
  assert.equal(rowsOf(box, 'ai').length, 20);
  assert.equal(rowsOf(box, 'ai')[0].querySelector('.wk-what').textContent, 'src/f100.py');
  assert.equal(groupOf(box, 'ai').querySelector('button[data-act=next]'), null, 'the last page');
  assert.ok(groupOf(box, 'ai').querySelector('button[data-act=prev]'));
  assert.equal(rowsOf(box, 'human').length, HUMAN.length, 'the other group stays as it was');
  await card.page(null);
  assert.equal(rowsOf(box, 'ai').length, WORK_ROWS);
  assert.equal(srv.asked.length, 3, 'back to the first rows asks nothing');
});

test('a suggested Edge opens the Review tab when the page gives it, where it is decided', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  let opened = 0;
  const card = new OpenItemsCard({ request: server([answer()]).request, openReview: () => { opened += 1; } });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  const buttons = groupOf(box, 'human').querySelectorAll('button[data-act=review]');
  assert.equal(buttons.length, 1, 'the Edge row alone');
  assert.equal(buttons[0].textContent, S.find.open.decide);
  buttons[0].click();
  assert.equal(opened, 1);
});

test('Home draws the card under its numbers and reads it after each answer of its own', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const homeAnswer = { result: { matrix: { columns: [], rows: [], cells: [], expects: { implements: [], verifies: [] }, excludedTypes: [], unreadableFiles: 0 }, launchers: [] },
    gui: { snapshotHash: 'h1' } };
  const asked = [];
  const request = async (path) => { asked.push(path); return path === '/api/home' ? homeAnswer : answer(); };
  const card = new OpenItemsCard({ request });
  const home = new HomeScreen({ request, card });
  assert.ok(home.element().contains(card.element()), 'the card stands in Home');
  await home.read();
  await settled();
  assert.deepEqual(asked, ['/api/home', '/api/open-items'], 'the numbers first, then the open items');
  assert.equal(card.state, 'shown');
  await home.read();
  await settled();
  assert.deepEqual(asked, ['/api/home', '/api/open-items', '/api/home', '/api/open-items']);
  assert.equal(new HomeScreen({ request }).element().querySelector('.hm-open'), null, 'a Home made without a card draws none');
});

test('the Overview draws the same card at the top of its grid, as it stands, under the cards that wait for a person', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  globalThis.ResizeObserver = class { observe() {} };
  t.after(() => { delete globalThis.ResizeObserver; });
  const card = new OpenItemsCard({ request: server([answer()]).request, span: 'span12', name: 'open-items-overview' });
  await card.read();
  const root = dom.el('main');
  dom.document.body.append(root);
  const screen = new OverviewScreen(root, { layerNames: {}, toast() {}, openNode() {}, openReport() {}, openList() {}, work: card });
  const quiet = {
    snapshotHash: 'h1', options: { topImpact: 5 }, project: {}, counts: { nodes: 1 }, layers: [{ layer: 'L0', count: 1, incoming: 0 }], layerFlows: [],
    impact: { items: [], more: 0 }, checks: { cycles: [], validationErrors: 0, validationWarnings: 0, isolatedNodes: 0, nodesWithoutContentSchema: 0, qualityFindings: { warning: 0, info: 0 } },
    validation: { status: 'passed', errors: [], foldedWarnings: 0 },
    relations: { totals: { confirmed: 0, suggested: 0, rejected: 0 }, byType: {}, watchPaths: { withPaths: 0, total: 0 }, suggestedPairs: { pairs: [], morePairs: 0, moreEdges: 0 } },
    contentSchemas: { withoutSchema: 0 }, quality: { status: 'reported' },
    implementation: { layers: ['L4'], artifacts: { files: 1, units: 0, filesWithUnits: 0 }, testRuns: { records: 0 }, units: { status: 'not_checked' },
      coverage: { implementationNodes: 0, withImplements: 0, specNodes: 0, specsWithVerifies: 0, specsWithPassingRun: 0 }, observations: { counts: {} },
      drift: { status: 'clean' }, nodes: [], tableRows: 0 },
    traces: { features: [], total: 0, gapped: 0, basis: 'confirmed' },
    items: { badRuns: 0, noTests: 0, noRun: 0, runsUnchecked: 0, noCode: 0, isolated: 0, withoutSchema: 0, quality: 0, findings: 0 },
    warnings: [], warningCount: 0,
  };
  screen.render(quiet, { cached: false, elapsedMs: 1, cli: {} }, null);
  const names = root.children.map((el) => el.className);
  assert.equal(names[0], 'span12 pendbox');
  assert.equal(names[1], 'hm-open span12', 'the open items right under the requests that wait for a person');
  assert.equal(root.children[1], card.element());
  assert.equal(rowsOf(root, 'human').length, HUMAN.length, 'drawn as it stands: the grid drawn again does not read it again');
  screen.render(quiet, { cached: false, elapsedMs: 1, cli: {} }, null);
  assert.equal(root.children[1], card.element());
});

test('a command is labelled without the --project of each of its parts, a quoted path with spaces or quotes included', async () => {
  const { cliLabel } = await import('../dom.mjs');
  const app = `'/work/it'"'"'s my app'`;
  assert.equal(cliLabel(`inspan validate --project ${app}`), 'inspan validate');
  assert.equal(cliLabel(`mkdir -p '/w/r' && test -e '/w/r/p.json' || inspan repair --all --out '/w/r/p.json' --project ${app} && inspan apply '/w/r/p.json' --approve --project ${app}`),
    "mkdir -p '/w/r' && test -e '/w/r/p.json' || inspan repair --all --out '/w/r/p.json' && inspan apply '/w/r/p.json' --approve");
  assert.equal(cliLabel('inspan recover tx_a --project /app && inspan recover tx_b --project /app'), 'inspan recover tx_a && inspan recover tx_b');
  assert.equal(cliLabel("inspan x --project '/a' --observe"), "inspan x --project '/a' --observe", 'only a trailing --project is left out');
});

test('a long category is one folded row that pages through that category alone, and a ledger question shows its state and batch', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const question = { category: 'questions', questionId: 'q_days', batchId: 'b_archive', state: 'open', blocking: true, text: 'How many days?',
    command: "inspan bulk map /w/ledger.json --index /w/index.json --project '/work/app'" };
  const first = answer({ human: [question], ai: [] });
  const fold = { category: 'code', total: 193, by: { state: { unobserved: 188, changed: 5 } },
    details: "inspan open-items --category code --details --owner ai --project '/work/app'",
    next: ["inspan artifact-observation record --state unobserved --state changed --project '/work/app'"] };
  first.result.work.ai = { total: 194, offset: 0, listed: 1, byCategory: { code: 193, implementation: 1 }, folded: [fold], rows: [AI[3]] };
  first.result.work.human.listed = 1;
  const codeRows = [AI[1], { ...AI[1], artifactId: 'a_2', path: 'src/b.py' }];
  const page = answer({ human: [], ai: [] });
  page.result.work = { ai: { total: 194, offset: 0, category: 'code', listed: 193, byCategory: { code: 193 }, folded: [], rows: codeRows } };
  const srv = server([first, page]);
  const card = new OpenItemsCard({ request: srv.request });
  const box = dom.el('div');
  box.append(card.element());
  await card.read();
  const human = rowsOf(box, 'human');
  assert.equal(human[0].dataset.category, 'questions');
  assert.equal(human[0].querySelector('.badge').textContent, S.ov.issues.state.open);
  assert.equal(human[0].querySelector('a.wk-batch').getAttribute('href'), '#focus/batch/b_archive');
  assert.equal(human[0].querySelector('button.cli').textContent, 'inspan bulk map /w/ledger.json --index /w/index.json');
  const ai = rowsOf(box, 'ai');
  assert.deepEqual(ai.map((row) => row.dataset.category), ['code', 'implementation'], 'the folded row first, then the rows not folded');
  assert.equal(ai[0].querySelector('.wk-what').textContent, S.find.open.folded(193, 'unobserved 188, changed 5'));
  assert.equal(ai[0].querySelector('button.cli').textContent, 'inspan artifact-observation record --state unobserved --state changed');
  assert.equal(groupOf(box, 'ai').querySelector('p.allrow'), null, 'the one row not folded is drawn: no "All N" for the group');
  await ai[0].querySelector('button[data-act=category]').click();
  await settled();
  assert.deepEqual(srv.asked, ['/api/open-items', '/api/open-items?who=ai&category=code&offset=0']);
  assert.deepEqual(rowsOf(box, 'ai').map((row) => row.querySelector('.wk-what').textContent), ['src/a.py', 'src/b.py']);
  assert.equal(groupOf(box, 'ai').querySelector('.wk-pager .note').textContent.trim(), S.find.open.range(1, 2, 193));
  assert.equal(workHow({ category: 'questions', state: 'stale' }), 'relink');
  assert.equal(workTarget(question), 'b_archive · How many days?');
});
