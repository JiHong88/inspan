// The Overview's three cards of lists (stage P4): the documents with an open section, the recorded
// questions and the recent changes. Each draws the first CARD_ROWS rows of its list as the server answered
// them, in the server's order, and "All N ›" with that list's total, which opens the list. The answers here
// are the samples of source-contract.json (real answers of tests/gui_source_fixture.py's store), and longer
// lists made from them. A document, a batch and a ChangeSet open in Focus at the contract's addresses.
// Without a ledger the two ledger cards say how to start the server with one, in the server's own words.
import assert from 'node:assert/strict';
import test from 'node:test';

import { PAGE } from '../find.mjs';
import { S } from '../i18n.mjs';
import { CARD_ROWS, OverviewScreen, bulkAttention, bulkView, focusLink, questionState } from '../overview.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';
import { installDom, installFetch, settled } from './fake-dom.mjs';
import { CONTRACT, requestFaults, sample } from './source-contract.mjs';

const MANY = 30;
const RECENT_URL = `/api/find?kind=changes&limit=${CARD_ROWS}`;
const address = (kind, id) => CONTRACT.values.addresses[kind].replace('{id}', id);

// A list answer of MANY rows made from a sample's rows: more than the server sends a card, and more than a card draws.
function longer(result, id) {
  const rows = Array.from({ length: MANY }, (_, i) => ({ ...structuredClone(result.rows[i % result.rows.length]), ...id(i) }));
  return { ...result, total: MANY, rows };
}

// A GET /api/bulk answer: the ledger's status beside the first rows and totals of the lists documents and questions.
const bulkOf = (documents, questions, more = {}) => ({ gui: { snapshotHash: 'h1', cli: 'inspan bulk status l.json --index i.json' },
  result: { progress: { total: 12, pending: 3, batched: 2, reflected: 4, reference: 1, excluded: 1, deferred: 1 }, projectMismatch: false, ledgerRevision: 7,
    warnings: 0, documents, questions, indexedDocuments: 5, blockingQuestions: questions && questions.rows.filter((q) => q.blocking).length, batchCount: 4, ...more } });

// The overview's figures with nothing to say beyond the cards tested here.
const quiet = () => ({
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
});
const gui = () => ({ cached: false, elapsedMs: 1, cli: { log: `inspan log --limit ${CARD_ROWS}`, validate: 'inspan validate', nodes: 'inspan list --summary' } });

function screenOn(t, more = {}) {
  const dom = installDom();
  t.after(dom.remove);
  globalThis.ResizeObserver = class { observe() {} };
  t.after(() => { delete globalThis.ResizeObserver; });
  const calls = { lists: [], addresses: [] };
  const root = dom.el('main');
  dom.document.body.append(root);
  const screen = new OverviewScreen(root, { layerNames: {}, toast() {}, openNode() {}, openReport() {}, openReview() {},
    openList: (query) => calls.lists.push(query), openAddress: (hash) => calls.addresses.push(hash), ...(typeof more === 'function' ? more(dom) : more) });
  return { dom, root, screen, calls };
}

const cardOf = (root, name) => root.querySelector(`section.card[data-card=${name}]`);
const titleOf = (card) => card.querySelector('h4 span').textContent;
const rowsOf = (card) => card.querySelectorAll('tbody tr');
const allOf = (card) => card.querySelector('p.allrow');

test('the documents card draws the first rows of the list `documents` as sent, CARD_ROWS at most, and "All K ›" opens that list', (t) => {
  const { root, screen, calls } = screenOn(t);
  const open = sample('documents', 'the open documents').result;
  screen.render(quiet(), gui(), bulkOf(open, sample('questions', 'every question').result));
  const card = cardOf(root, 'documents');
  assert.equal(titleOf(card), S.ov.bulk.title);
  const rows = rowsOf(card);
  assert.deepEqual(rows.map((tr) => tr.querySelector('button.docname').dataset.doc), open.rows.map((row) => row.id), 'the server\'s rows in its order');
  // The section progress is text: open of all, the sections per state in words, the Nodes, the questions.
  const first = open.rows[0];
  const cells = rows[0].querySelectorAll('td').map((td) => td.textContent);
  const slash = first.path.lastIndexOf('/');
  assert.equal(cells[0].startsWith(first.path.slice(slash + 1)), true, 'the file name first');
  assert.equal(rows[0].querySelector('button.docname').title, S.ov.bulk.docTitle(first.path), 'the whole path in the title');
  assert.deepEqual(cells.slice(1), [S.ov.bulk.ofSections(first.open, first.sections), S.ov.bulk.docBar(first.states),
    S.ov.bulk.docNodes(first.nodes.exact, first.nodes.approximate), S.ov.bulk.docQuestions(first.questions, first.blocking)]);
  assert.equal(card.querySelectorAll('.docbar, .track, .lpill, .dchip').length, 0, 'no bar, pill or chip in a row');
  // A path opens its document Focus; "All K ›" the list.
  rows[0].querySelector('button.docname').click();
  assert.deepEqual(calls.addresses, [address('doc', first.id)]);
  assert.equal(focusLink('doc', first.id), address('doc', first.id));
  assert.equal(allOf(card).textContent, S.ov.all(open.total));
  assert.equal(allOf(card).querySelector('button').getAttribute('aria-label'), S.ov.allName(open.total, S.ov.bulk.allDocs), 'named by what it counts (page-truth-3)');
  allOf(card).querySelector('button').click();
  assert.deepEqual(calls.lists, [{ kind: 'documents' }]);
  assert.deepEqual(requestFaults('/api/find', { kind: 'documents', limit: PAGE }), [], 'a list the contract names');
  // The summary counts every document, the batches and the sections, as the server counted them.
  const summary = card.querySelector('p.summary').textContent;
  for (const part of [`${S.ov.bulk.documents} 5`, `${S.ov.bulk.batches} 4`, `${S.ov.bulk.sections} 12`, `${S.ov.bulk.pending} 3`]) assert.ok(summary.includes(part), part);

  // The Nodes made from a document, exact and approximate each in its place, and none as a dot.
  const counted = { ...open, rows: [{ ...structuredClone(first), nodes: { exact: 3, approximate: 1 } }, { ...structuredClone(first), id: 'f_0000000000000002', nodes: { exact: 0, approximate: 0 } }] };
  screen.render(quiet(), gui(), bulkOf(counted, sample('questions', 'every question').result));
  assert.deepEqual(rowsOf(cardOf(root, 'documents')).map((tr) => tr.querySelectorAll('td')[3].textContent), [S.ov.bulk.docNodes(3, 1), '·']);
  assert.notEqual(S.ov.bulk.docNodes(3, 1), S.ov.bulk.docNodes(1, 3));

  // More rows than a card draws: the first CARD_ROWS, and the total the server sent.
  const long = longer(open, (i) => ({ id: `f_${String(i).padStart(16, '0')}`, path: `docs/part_${i}.md` }));
  screen.render(quiet(), gui(), bulkOf(long, sample('questions', 'every question').result));
  const drawn = cardOf(root, 'documents');
  assert.deepEqual(rowsOf(drawn).map((tr) => tr.querySelector('button.docname').dataset.doc), long.rows.slice(0, CARD_ROWS).map((row) => row.id));
  assert.equal(allOf(drawn).textContent, S.ov.all(MANY));
  // No document with an open section: a sentence, and "All 0 ›" opens nothing.
  screen.render(quiet(), gui(), bulkOf({ ...open, total: 0, rows: [] }, sample('questions', 'every question').result));
  const none = cardOf(root, 'documents');
  assert.ok(none.querySelectorAll('p.note').some((p) => p.textContent === S.ov.bulk.noOpen));
  assert.equal(allOf(none).querySelectorAll('button').length, 0);
});

test('the recorded questions card: the first rows of `questions`, blocking first as sent, its batch and document in Focus, "All N ›"', (t) => {
  const { root, screen, calls } = screenOn(t);
  const every = sample('questions', 'every question').result;
  screen.render(quiet(), gui(), bulkOf(sample('documents', 'the open documents').result, every));
  const card = cardOf(root, 'questions');
  assert.equal(titleOf(card), `${S.ov.issues.title} · ${S.ov.issues.counts(every.total, 0)}`);
  const rows = rowsOf(card);
  assert.equal(rows.length, every.rows.length);
  rows.forEach((tr, i) => {
    const q = every.rows[i];
    assert.equal(tr.querySelector('.qline').title, q.text);
    const badge = tr.querySelector('.qline .badge');
    assert.equal(badge ? badge.textContent : null, q.blocking ? `! ${S.ov.issues.blocking}` : null, 'blocking in a symbol and a word');
    assert.equal(tr.querySelector('button[data-batch]').dataset.batch, q.batchId);
    const state = questionState(q);
    assert.equal(tr.querySelector('[data-state]').dataset.state, state, 'the state its batch gives');
    assert.equal(tr.querySelector('[data-state]').textContent, S.ov.issues.state[state]);
    const ask = tr.querySelector('button.ask');
    assert.equal(ask ? ask.title : null, S.ov.issues.ask[state] ? S.ov.issues.ask[state](q) : null, 'a request to answer it, unless its batch was withdrawn');
    const cells = tr.querySelectorAll('td').map((td) => td.textContent);
    assert.equal(cells[3], q.first.path.split('/').pop(), 'one document: no "and N more"');
    assert.equal(cells[4], q.nodes ? String(q.nodes) : '·');
  });
  assert.deepEqual(every.rows.map((q) => q.blocking), [...every.rows.map((q) => q.blocking)].sort((a, b) => b - a), 'the sample is blocking first');
  rows[0].querySelector('button[data-batch]').click();
  rows[0].querySelector('button[data-doc]').click();
  assert.deepEqual(calls.addresses, [address('batch', every.rows[0].batchId), address('doc', every.rows[0].first.id)]);
  assert.equal(allOf(card).querySelector('button').getAttribute('aria-label'), S.ov.allName(every.total, S.ov.issues.allQuestions));
  allOf(card).querySelector('button').click();
  assert.deepEqual(calls.lists, [{ kind: 'questions' }]);
  assert.deepEqual(requestFaults('/api/find', { kind: 'questions', limit: PAGE }), []);
  // A ledger at Core's limits: 50 rows of 300 on a page of the list, ten on the card.
  const wide = sample('questions', 'a ledger at the limits: the questions of a document of long names').result;
  screen.render(quiet(), gui(), bulkOf(sample('documents', 'the open documents').result, wide));
  const drawn = cardOf(root, 'questions');
  assert.equal(rowsOf(drawn).length, CARD_ROWS);
  assert.deepEqual(rowsOf(drawn).map((tr) => tr.querySelector('button[data-batch]').dataset.batch), wide.rows.slice(0, CARD_ROWS).map((q) => q.batchId));
  rowsOf(drawn).forEach((tr, i) => { // the documents of a question and its related Nodes, as counted by the server
    const q = wide.rows[i];
    const cells = tr.querySelectorAll('td').map((td) => td.textContent);
    assert.equal(cells[3], `${q.first.path.split('/').pop()} ${S.ov.andMore(q.documents - 1)}`, q.id);
    assert.equal(cells[4], String(q.nodes), q.id);
  });
  assert.ok(wide.rows.every((q) => q.documents > 1 && q.nodes !== q.documents), 'the sample tells the documents from the related Nodes');
  assert.equal(titleOf(drawn), `${S.ov.issues.title} · ${S.ov.issues.counts(300, 0)}`);
  assert.equal(allOf(drawn).textContent, S.ov.all(300));
  // The list's total and its blocking ones are still read from the answer (bulkAttention).
  assert.deepEqual(bulkAttention(bulkView(bulkOf(null, wide))).questions, { total: 300, blocking: wide.rows.filter((q) => q.blocking).length });
});

test('a question\'s state is read from its batch alone, and nothing says it was answered: the ledger keeps no answer', () => {
  const row = (batchState, blocking) => ({ batchState, blocking });
  assert.equal(questionState(row('not_applied', true)), 'open');
  assert.equal(questionState(row('unlinked', false)), 'open');
  assert.equal(questionState(row('reverted', true)), 'open', 'rolled back: what it asked is open again');
  assert.equal(questionState(row('status_failed', false)), 'open');
  assert.equal(questionState(row('reflected', true)), 'stale', 'the rule of the ledger\'s stale_questions warning');
  assert.equal(questionState(row('reflected', false)), 'carried');
  assert.equal(questionState(row('withdrawn', true)), 'withdrawn');
  // A row the server gave its state (ledger_sources.question_state, the same table) keeps it.
  assert.equal(questionState({ ...row('reflected', true), state: 'stale' }), 'stale');
  assert.equal(questionState({ ...row('not_applied', false), state: 'open' }), 'open');
  assert.equal(ko.S.ov.issues.title, '질문과 가정');
  assert.equal(en.S.ov.issues.title, 'Questions and assumptions');
  for (const table of [ko.S, en.S]) {
    const I = table.ov.issues;
    assert.deepEqual(Object.keys(I.state), ['open', 'stale', 'carried', 'moved', 'answered', 'withdrawn']);
    for (const [state, text] of Object.entries(I.state)) if (state !== 'answered') assert.doesNotMatch(text, /해결|답했|답함|\banswered\b|\bresolved\b/i, text);
    assert.ok(I.state.answered && I.state.moved);
    for (const text of Object.values(I.stateTitle)) assert.doesNotMatch(text, /해결|\bresolved\b/i, text);
    assert.equal(I.ask.withdrawn, undefined, 'a withdrawn batch asks nothing');
    const q = { id: 'q1', batchId: 'b_one', text: 'Which rule wins?' };
    for (const state of ['open', 'stale', 'carried']) {
      const ask = I.ask[state](q);
      for (const piece of [q.id, q.batchId, q.text, 'bulk link --proposal-file'].slice(0, state === 'carried' ? 3 : 4)) assert.ok(ask.includes(piece), `${state}: ${piece}`);
      assert.doesNotMatch(ask, /--approve|inspan approve/, 'the AI never approves or applies');
    }
  }
});

test('the assumptions stand under the questions: each with its batch and document, and the list of batches where they are read whole', (t) => {
  const { root, screen, calls } = screenOn(t);
  const every = sample('questions', 'every question').result;
  const assumptions = { total: 14, rows: Array.from({ length: 12 }, (_, i) => ({ batchId: 'b_one', batchState: 'reflected', number: i + 1, text: `Assume ${i}`,
    documents: i ? 1 : 3, first: { id: 'f_0123456789abcdef', path: 'docs/design.md' } })) };
  screen.render(quiet(), gui(), bulkOf(sample('documents', 'the open documents').result, every, { assumptions }));
  const card = cardOf(root, 'questions');
  assert.equal(titleOf(card), `${S.ov.issues.title} · ${S.ov.issues.counts(every.total, 14)}`);
  assert.deepEqual(card.querySelectorAll('h5').map((h5) => h5.textContent), [S.ov.issues.questionsHead, S.ov.issues.assumptionsHead]);
  const rows = card.querySelector('.ovas').querySelectorAll('tbody tr');
  assert.equal(rows.length, CARD_ROWS, 'ten rows whatever the answer holds');
  assert.equal(rows[0].querySelector('.qline').textContent, 'Assume 0');
  const cells = rows[0].querySelectorAll('td').map((td) => td.textContent);
  assert.equal(cells[2], `design.md ${S.ov.andMore(2)}`);
  rows[0].querySelector('button[data-batch]').click();
  assert.deepEqual(calls.addresses, [address('batch', 'b_one')]);
  const batches = card.querySelector('button[data-act=batches]');
  assert.equal(batches.textContent, S.ov.issues.allAssumptions(14));
  batches.click();
  assert.deepEqual(calls.lists, [{ kind: 'batches' }]);
  screen.render(quiet(), gui(), bulkOf(sample('documents', 'the open documents').result, every, { assumptions: { total: 0, rows: [] } }));
  const none = cardOf(root, 'questions');
  assert.ok(none.querySelectorAll('p.note').some((p) => p.textContent === S.ov.issues.noAssumptions));
  assert.equal(none.querySelector('button[data-act=batches]'), null);
});

test('the recent changes card: the first page of `changes`, each row opening its ChangeSet Focus, "All N ›" the list', async (t) => {
  const { root, screen, calls } = screenOn(t);
  const records = sample('changes', 'the records').result;
  const shown = records.rows.slice(0, CARD_ROWS); // the sample may hold more rows than a card draws
  let answer = { result: records, gui: {} };
  const net = installFetch((url) => (typeof answer === 'function' ? answer(url) : answer));
  t.after(net.remove);
  screen.render(quiet(), gui(), null);
  const card = cardOf(root, 'changes');
  assert.equal(titleOf(card), S.ov.recent);
  assert.equal(card.querySelector('p.note').textContent, S.ov.recentLoading, 'before the answer');
  await screen.loadRecent();
  assert.deepEqual(net.asked, [RECENT_URL]);
  assert.deepEqual(requestFaults('/api/find', { kind: 'changes', limit: CARD_ROWS }), [], 'a request the contract names');
  const items = card.querySelectorAll('ul.recent li');
  assert.deepEqual(items.map((li) => li.querySelector('button').dataset.change), shown.map((row) => row.id));
  items.forEach((li, i) => {
    const row = shown[i];
    assert.equal(li.querySelector('button').textContent, row.trigger.reason || row.trigger.targetId || row.id);
    const state = row.status === 'failed' ? 'failed' : row.executionStatus !== 'committed' ? row.executionStatus : null;
    assert.equal(li.querySelector('span.note') ? li.querySelector('span.note').textContent : null, state ? ` · ${S.ov.execution[state]}` : null);
  });
  items[0].querySelector('button').click();
  assert.deepEqual(calls.addresses, [address('change', records.rows[0].id)]);
  assert.equal(allOf(card).textContent, S.ov.all(records.total));
  assert.equal(allOf(card).querySelector('button').getAttribute('aria-label'), S.ov.allName(records.total, S.ov.allChanges));
  for (const table of [en.S, ko.S]) assert.ok(table.ov.allName(7, 'x').startsWith(table.ov.all(7).replace(' ›', '')), 'the visible words first in the name');
  allOf(card).querySelector('button').click();
  assert.deepEqual(calls.lists, [{ kind: 'changes' }]);
  // Its command prints the card's rows: `inspan log --limit CARD_ROWS`, shown only while the
  // list's head names a command (every entry has a record file); the sample has entries without one.
  const chip = card.querySelector('h4 .cli');
  assert.equal(chip.textContent, `inspan log --limit ${CARD_ROWS}`);
  assert.equal(records.head.cli, null);
  assert.equal(chip.hidden, true, 'the log would print entries the card does not draw');
  answer = { result: { ...records, head: { ...records.head, cli: 'inspan log --summary --limit 1', field: 'total' } }, gui: {} };
  await screen.loadRecent();
  assert.equal(chip.hidden, false, 'every entry has a record file: the log prints the card\'s rows');

  // A page longer than a card: CARD_ROWS rows, and the list's total.
  answer = { result: longer(records, (i) => ({ id: `chg_recent_${String(i).padStart(2, '0')}` })), gui: {} };
  await screen.loadRecent();
  assert.equal(card.querySelectorAll('ul.recent li').length, CARD_ROWS);
  assert.equal(allOf(card).textContent, S.ov.all(MANY));
  // A load that a later one overtook paints nothing; a failed read says why in the card.
  answer = { result: { ...records, total: 1, rows: records.rows.slice(0, 1) }, gui: {} };
  await screen.loadRecent(() => true);
  assert.equal(card.querySelectorAll('ul.recent li').length, CARD_ROWS, 'the late answer was dropped');
  answer = () => { throw new Error('network down'); };
  await screen.loadRecent();
  assert.equal(card.querySelectorAll('.error').length, 1);
  // The grid drawn again (a retried ledger) keeps the recent changes it has.
  answer = { result: records, gui: {} };
  await screen.loadRecent();
  screen.render(quiet(), gui(), null);
  assert.equal(cardOf(root, 'changes').querySelectorAll('ul.recent li').length, shown.length);
});

test('the harness band\'s Apply stage opens a recent ChangeSet in Focus through the page\'s openAddress', (t) => {
  const { screen, calls } = screenOn(t, (dom) => ({ harness: dom.el('section') }));
  const items = sample('changes', 'the records').result.rows.map((row) => ({ changeSetId: row.id, createdAt: row.createdAt,
    approval: { status: 'approved' }, executionStatus: row.executionStatus, trigger: row.trigger }));
  screen.harness.render({ overview: quiet(), status: null, history: { items, total: items.length, hasMore: false, counts: null }, bulk: null });
  screen.harness.showStage('apply');
  const buttons = screen.harness.box.querySelectorAll('.hrecent li button');
  assert.ok(buttons.length > 0);
  buttons[0].click();
  assert.deepEqual(calls.addresses, [address('change', items[0].changeSetId)]);
});

test('a load draws the grid, then asks for the recent changes; a later load\'s answer is the one drawn', async (t) => {
  const { screen } = screenOn(t);
  const waiting = [];
  const net = installFetch((url) => {
    if (url.startsWith('/api/overview')) return { result: quiet(), gui: gui() };
    if (url.startsWith('/api/bulk')) return { result: null, gui: { snapshotHash: 'h1' } };
    if (url.startsWith('/api/pending')) return { result: { items: [], total: 0, skipped: [], skippedCounts: {} }, gui: {} };
    return new Promise((resolve) => waiting.push(resolve));
  });
  t.after(net.remove);
  const first = screen.show();
  await settled();
  await settled();
  assert.deepEqual(net.asked.slice(-2), [RECENT_URL, '/api/pending'], 'then the pending requests (pending.mjs)');
  const second = screen.show(true);
  await settled();
  await settled();
  waiting[1]({ result: { ...sample('changes', 'the records').result }, gui: {} });
  await second;
  waiting[0]({ result: { ...sample('changes', 'the records').result, total: 1, rows: [] }, gui: {} });
  await first;
  assert.equal(screen.recent.total, sample('changes', 'the records').result.total, 'the first load\'s late answer is dropped');
});

test('without a ledger the two ledger cards say how to start the server with one, in the server\'s words; an unreadable one says why', (t) => {
  const { root, screen } = screenOn(t);
  const unavailable = sample('documents', 'without a ledger: every document').result.head.unavailable;
  assert.equal(unavailable.state, 'no_ledger');
  screen.render(quiet(), gui(), { result: null, gui: { cli: 'inspan bulk status <ledger> --index <index>', unavailable } });
  for (const [name, words] of [['documents', S.ov.bulk.noLedger], ['questions', S.ov.issues.noLedger]]) {
    const card = cardOf(root, name);
    const note = card.querySelector('p.noledger');
    assert.ok(note.textContent.startsWith(words), name);
    assert.ok(note.querySelector('button.cli').title.endsWith(unavailable.cli), `${name}: the server's own command`);
    assert.equal(card.querySelectorAll('table').length, 0);
  }
  assert.equal(root.querySelectorAll('ul.attention li[data-item=recordedQuestions]').length, 0);
  // A ledger the lists could not read: the status draws, each card says why.
  const unread = sample('documents', 'a ledger that cannot be read').result;
  const questions = { ...sample('questions', 'every question').result, total: null, rows: [], head: { ...unread.head, title: 'questions.all' } };
  screen.render(quiet(), gui(), bulkOf(unread, questions, { indexedDocuments: null, blockingQuestions: null, batchCount: null }));
  for (const name of ['documents', 'questions']) {
    const card = cardOf(root, name);
    assert.equal(card.querySelectorAll('.error').length, 1, name);
    assert.ok(card.querySelector('.error').textContent.includes(unread.head.unavailable.error.code), name);
  }
  assert.ok(cardOf(root, 'documents').querySelector('.secbar'), 'the progress bar of the status still draws');
});
