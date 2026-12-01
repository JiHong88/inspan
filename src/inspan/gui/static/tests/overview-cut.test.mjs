// The Overview tab cut to what one look takes in (stage P4). Every card draws CARD_ROWS rows at most,
// whatever the answer holds: here each list of the answer holds 30. A card that has a list says so with
// "All N ›", N the total the server sent for that list, and opens it. The folded "Detailed figures" are built
// when they are first opened. A load that a later one overtook never draws, and "model changed" draws the
// model again as it did before the cut.
import assert from 'node:assert/strict';
import test from 'node:test';

import { bulkLoader } from '../bulk.mjs';
import { findAddress, findQuery } from '../find.mjs';
import { S } from '../i18n.mjs';
import { CARD_ROWS, OverviewScreen, gapWords } from '../overview.mjs';
import { installDom, installFetch, settled } from './fake-dom.mjs';

const MANY = 30;
const range = (n) => Array.from({ length: n }, (_, i) => i);
const pad = (i) => String(i).padStart(2, '0');

// A GET /api/overview answer whose every list holds MANY entries: more than the server sends, and more than a card draws.
function bigAnswer() {
  const feature = (i) => ({ id: `n_feat_${pad(i)}`, key: `FEAT-${pad(i)}`, layer: 'L6', type: 'feature_spec', title: `Feature ${i}`, revision: 1,
    lifecycle: 'draft', implements: [], verifies: [], suggestedImplements: [], suggestedVerifies: [], latestTestRun: null,
    counts: i % 2 ? { L1: 1 } : {}, gaps: i % 2 ? ['L2', 'code', 'tests'] : ['L1', 'L2', 'code', 'tests'] });
  const node = (i) => ({ id: `n_arc_${pad(i)}`, key: `ARC-${pad(i)}`, layer: 'L4', title: `Api ${i}`, implementationLayer: true,
    implements: [], verifies: [], suggestedImplements: [], suggestedVerifies: [], latestTestRun: null });
  return {
    snapshotHash: 'h-big', options: { topImpact: 5 }, project: {}, counts: { nodes: 61 },
    layers: ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'].map((layer) => ({ layer, count: layer === 'L6' ? MANY : layer === 'L4' ? MANY : 1 })),
    layerFlows: [], impact: { items: [], more: 0 },
    checks: { cycles: [['n_a', 'n_b'], ['n_c', 'n_d']], validationErrors: MANY, validationWarnings: 4, isolatedNodes: MANY, nodesWithoutContentSchema: MANY, qualityFindings: { warning: 0, info: 0 } },
    validation: { status: 'failed', errors: range(MANY).map((i) => `error ${i}`), foldedWarnings: 2 },
    relations: { totals: { confirmed: 0, suggested: MANY * 3, rejected: 0 }, byType: {}, watchPaths: { withPaths: 0, total: 0 },
      suggestedPairs: { pairs: range(MANY).map((i) => ({ from: 'L4', to: `L${i % 7}`, count: 100 - i })), morePairs: 0, moreEdges: 0 } },
    contentSchemas: { withoutSchema: MANY }, quality: { status: 'reported' },
    implementation: { layers: ['L4', 'L5'], artifacts: { files: 2, units: 0, filesWithUnits: 0 }, testRuns: { records: 0 }, units: { status: 'checked', missing: 3 },
      coverage: { implementationNodes: MANY, withImplements: 0, withConfirmedImplements: 0, specNodes: MANY, specsWithVerifies: 0, specsWithConfirmedVerifies: 0, specsWithPassingRun: 0 },
      observations: { counts: { changed: 2 } }, drift: { status: 'clean' }, nodes: range(MANY).map(node), tableRows: 45 },
    traces: { features: range(MANY).map(feature), total: 41, gapped: 37, basis: 'confirmed' },
    items: { badRuns: 3, noTests: MANY, noRun: 2, runsUnchecked: 5, noCode: MANY, isolated: MANY, withoutSchema: MANY, quality: 4, findings: 6 },
    warnings: range(MANY).map((i) => `warning ${i}`), warningCount: 44,
    broken: { count: 52, byKind: {}, items: range(MANY).map((i) => ({ entity: 'edge', id: `e_${pad(i)}`, path: `model/edges/e_${pad(i)}.json`, cause: 'invalid_json', errors: ['x'] })),
      detachedCount: 3 },
  };
}

const bigGui = () => ({ cached: false, elapsedMs: 1, cli: {},
  repair: { check: 'inspan repair --check', all: null, targets: 0, byPath: {}, states: {} } });

function screenOn(t, more = {}) {
  const dom = installDom();
  t.after(dom.remove);
  globalThis.ResizeObserver = class { observe() {} };
  t.after(() => { delete globalThis.ResizeObserver; });
  const calls = { lists: [], broken: 0, review: 0 };
  const root = dom.el('main');
  dom.document.body.append(root);
  const screen = new OverviewScreen(root, { layerNames: {}, toast() {}, openNode() {}, openReport() {},
    openList: (query) => calls.lists.push(findAddress(findQuery(query))), openReview: () => { calls.review += 1; }, ...more });
  return { dom, root, screen, calls };
}

const cardTitled = (root, title) => root.querySelectorAll('section.card').find((card) => card.querySelector('h4 span').textContent.startsWith(title));
const bodyRows = (card) => card.querySelectorAll('tbody tr');

// The other tests read CARD_ROWS from overview.mjs, so a change of it, here and in gui/overview.py together,
// would leave them passing; this one and its twin in tests/test_gui_overview_cut.py name the number itself.
test('a card draws 10 rows at most: CARD_ROWS is the number of the plan, as on the server', () => {
  assert.equal(CARD_ROWS, 10);
});

test('every card draws CARD_ROWS rows at most, whatever the answer holds', (t) => {
  const { root, screen } = screenOn(t);
  screen.render(bigAnswer(), bigGui(), null);
  assert.equal(root.querySelectorAll('.error').length, 0, 'every card was built');
  assert.equal(bodyRows(cardTitled(root, S.ov.traces)).length, CARD_ROWS, 'feature traces');
  const broken = cardTitled(root, S.ov.brokenTitle);
  assert.equal(bodyRows(broken).length, CARD_ROWS, 'broken records');
  assert.equal(broken.querySelector('h4 span').textContent, `${S.ov.brokenTitle} 52`, 'the title counts every broken record');
  const pairs = cardTitled(root, S.ov.issues.suggestedTitle);
  assert.equal(pairs.querySelectorAll('.pairs .v').length, CARD_ROWS, 'suggested Edge pairs');
  const warnings = root.querySelector('.warnbox');
  assert.equal(warnings.querySelectorAll('li').filter((li) => !li.classList.contains('more')).length, CARD_ROWS, 'warnings');
  assert.equal(warnings.querySelector('li.more').textContent, S.ov.moreWarnings(44 - CARD_ROWS), 'the rest is a number in words');
  const attention = root.querySelector('ul.attention');
  const lines = attention.children.filter((li) => li.dataset.item);
  assert.equal(lines.length, CARD_ROWS, 'model checks: 11 items, 10 lines');
  assert.equal(attention.querySelectorAll('li.rest').length, 1, 'the rest in one line');
  assert.equal(attention.querySelector('li.rest').querySelectorAll('button').length, 0, 'named in words, nothing to press');
  // The folded figures: the implementation table and the errors, once opened.
  const fold = root.querySelectorAll('details.ovdetails').at(-1);
  fold.open = true;
  fold.fire('toggle');
  assert.equal(bodyRows(fold.querySelector('.impltable')).length, CARD_ROWS, 'implementation table');
  assert.ok(fold.querySelectorAll('p.note').some((p) => p.textContent === S.ov.implShown(CARD_ROWS, 45)));
  assert.equal(fold.querySelectorAll('ul.errors li').length, 5, 'structural errors: five named, the number counts all');
});

test('the rows keep the order the server sent, and the attention lines go errors, warnings, the rest', (t) => {
  const { root, screen } = screenOn(t);
  const d = bigAnswer();
  d.traces.features.reverse(); // the server's order is the order drawn: the page sorts nothing
  screen.render(d, bigGui(), null);
  const traceRows = bodyRows(cardTitled(root, S.ov.traces));
  assert.deepEqual(traceRows.map((tr) => tr.dataset.id), d.traces.features.slice(0, CARD_ROWS).map((f) => f.id));
  const gapLine = traceRows[0].querySelector('td.gaps .gapline');
  assert.equal(gapLine.textContent, gapWords(d.traces.features[0].gaps).join(' · '), 'the gaps in words');
  assert.equal(gapLine.title, gapLine.textContent, 'one line, cut when long: every gap in its tooltip');
  assert.equal(gapLine.querySelectorAll('span').length, d.traces.features[0].gaps.length, 'one unbroken phrase a gap');
  assert.deepEqual(bodyRows(cardTitled(root, S.ov.brokenTitle)).map((tr) => tr.querySelector('code.path').textContent),
    d.broken.items.slice(0, CARD_ROWS).map((entry) => entry.path));
  const counts = cardTitled(root, S.ov.issues.suggestedTitle).querySelectorAll('.pairs .v').map((v) => Number(v.textContent));
  assert.deepEqual(counts, d.relations.suggestedPairs.pairs.slice(0, CARD_ROWS).map((p) => p.count));
  const tones = root.querySelector('ul.attention').children.filter((li) => li.dataset.item).map((li) => li.className);
  const rank = { err: 0, warn: 1, info: 2 };
  assert.deepEqual(tones, [...tones].sort((a, b) => rank[a] - rank[b]), 'by severity');
  assert.equal(tones[0], 'err');
});

// An /api/bulk answer with one document with an open section and one recorded question: the ledger's two cards are drawn.
const states = (over) => ({ pending: 0, batched: 0, reflected: 0, reference: 0, excluded: 0, deferred: 0, ...over });
const ledger = () => ({ gui: { snapshotHash: 'h-big' }, result: { progress: states({ total: 2, pending: 1, reflected: 1 }), projectMismatch: false,
  indexedDocuments: 1, blockingQuestions: 0, batchCount: 0,
  documents: { kind: 'documents', total: 1, head: { cli: null, unavailable: null },
    rows: [{ id: 'f_0123456789abcdef', path: 'arc/a.md', classification: 'design', sections: 2, states: states({ reflected: 1, pending: 1 }), open: 1,
      nodes: { exact: 0, approximate: 0 }, batches: 0, questions: 1, blocking: 0 }] },
  questions: { kind: 'questions', total: 1, head: { cli: 'inspan bulk map l.json --index i.json', unavailable: null },
    rows: [{ id: 'q_1', batchId: 'b_one', blocking: false, text: 'Which one?', batchState: 'reflected', documents: 1,
      first: { id: 'f_0123456789abcdef', path: 'arc/a.md' }, nodes: 0 }] } } });
const noLedger = () => ({ result: null, gui: { cli: 'inspan bulk status <ledger> --index <index>',
  unavailable: { state: 'no_ledger', cli: 'inspan gui --ledger <ledger> --index <index> --project /work/app', error: null } } });

test('a trace row stays one line: the code cell is the first file name, then its folder, the rest counted', (t) => {
  const { root, screen } = screenOn(t);
  const d = bigAnswer();
  const paths = ['app/src/main/deep/folder/ModuleController.java', 'app/src/other/Second.java', 'Third.py'];
  Object.assign(d.traces.features[0], { implements: paths, suggestedImplements: [paths[0]] });
  screen.render(d, bigGui(), null);
  const cell = bodyRows(cardTitled(root, S.ov.traces))[0].querySelector('button.tfiles');
  assert.deepEqual(cell.children.map((child) => child.className || child.tagName.toLowerCase()), ['code', 'dir', 'st st-suggested', 'more'],
    'the name before its folder, so the folder is what gives way');
  assert.equal(cell.querySelector('code').textContent, 'ModuleController.java');
  assert.equal(cell.querySelector('.dir').textContent, '…/folder/');
  assert.equal(cell.querySelector('.more').textContent, S.ov.andMore(2));
  assert.deepEqual(cell.title.split('\n'), [`${paths[0]} (${S.bindingSuggested})`, paths[1], paths[2]], 'every whole path in the tooltip');
});

test('the cards come in one order', (t) => {
  // The pending-approval card's place comes first; it stays hidden until /api/pending lists a request (pending.mjs).
  const PENDING_SLOT = 'span12 pendbox';
  const { root, screen } = screenOn(t);
  const name = (el) => (el.matches('section.card') ? el.querySelector('h4 span').textContent
    : el.matches('details') ? el.querySelector('summary').textContent : el.className);
  screen.render(bigAnswer(), bigGui(), ledger());
  assert.equal(root.querySelectorAll('.error').length, 0, 'every card was built');
  assert.deepEqual(root.children.map(name), [PENDING_SLOT, `${S.ov.brokenTitle} 52`, S.ov.ladder.title, S.ov.attention, S.ov.recent, S.ov.bulk.title, S.ov.traces,
    `${S.ov.issues.title} · ${S.ov.issues.counts(1, 0)}`, `${S.ov.issues.suggestedTitle} 90`, 'card span12 warnbox', S.ov.details, 'span12 actions']);
  screen.render(bigAnswer(), bigGui(), noLedger());
  assert.deepEqual(root.children.map(name), [PENDING_SLOT, `${S.ov.brokenTitle} 52`, S.ov.ladder.title, S.ov.attention, S.ov.recent, S.ov.bulk.title, S.ov.traces,
    S.ov.issues.title, `${S.ov.issues.suggestedTitle} 90`, 'card span12 warnbox', S.ov.details, 'span12 actions'], 'no ledger served: its two cards say how to start with one');
  screen.render(bigAnswer(), bigGui(), null);
  assert.deepEqual(root.children.map(name), [PENDING_SLOT, `${S.ov.brokenTitle} 52`, S.ov.ladder.title, S.ov.attention, S.ov.recent, S.ov.traces,
    `${S.ov.issues.suggestedTitle} 90`, 'card span12 warnbox', S.ov.details, 'span12 actions'], 'no /api/bulk answer at all: no ledger card');
});

test('"All N ›" opens the whole list, N being the total the server sent for it; zero opens nothing', async (t) => {
  const { root, screen, calls } = screenOn(t);
  screen.render(bigAnswer(), bigGui(), null);
  const all = (title) => cardTitled(root, title).querySelector('p.allrow button');
  assert.equal(all(S.ov.traces).textContent, S.ov.all(41));
  all(S.ov.traces).click();
  assert.equal(all(S.ov.brokenTitle).textContent, S.ov.all(52));
  all(S.ov.brokenTitle).click();
  assert.deepEqual(calls.lists, ['#find/features', '#find/broken']);
  const review = cardTitled(root, S.ov.issues.suggestedTitle).querySelector('p.allrow button');
  assert.equal(review.textContent, S.ov.allReview, 'the Review tab is no list with a total: no number');
  review.click();
  assert.equal(calls.review, 1);
  // With the page's own opener of broken records, the card uses it.
  const own = screenOn(t, { openBroken: () => { own.calls.broken += 1; } });
  own.screen.render(bigAnswer(), bigGui(), null);
  cardTitled(own.root, S.ov.brokenTitle).querySelector('p.allrow button').click();
  assert.deepEqual([own.calls.broken, own.calls.lists], [1, []]);
  // No gap and no feature: the number is text.
  const none = bigAnswer();
  none.traces = { ...none.traces, features: [], gapped: 0 };
  screen.render(none, bigGui(), null);
  const card = cardTitled(root, S.ov.traces);
  assert.equal(card.querySelector('p.allrow button').textContent, S.ov.all(41), 'no feature with a gap: still every feature');
  assert.equal(screen.allRow(0, () => assert.fail('nothing opens')).querySelectorAll('button').length, 0);
  assert.equal(screen.allRow(0, null).textContent, S.ov.all(0));
});

test('the detailed figures are built when first opened, once', (t) => {
  const { root, screen } = screenOn(t);
  screen.render(bigAnswer(), bigGui(), null);
  const fold = root.querySelectorAll('details.ovdetails').at(-1);
  assert.equal(fold.children.length, 1, 'only the summary before it is opened');
  assert.equal(root.querySelectorAll('.impltable').length, 0);
  fold.fire('toggle'); // closed: nothing is built
  assert.equal(fold.children.length, 1);
  fold.open = true;
  fold.fire('toggle');
  assert.equal(fold.querySelectorAll('section.card').length, 4);
  fold.open = false;
  fold.fire('toggle');
  fold.open = true;
  fold.fire('toggle');
  assert.equal(fold.querySelectorAll('section.card').length, 4, 'opened again: the same cards, not a second set');
});

// The screen's loading with the drawing left out: `draw` notes what it was given.
function loadingScreen(t, answers) {
  const dom = installDom();
  t.after(dom.remove);
  const net = installFetch((url) => answers(url));
  t.after(() => { net.remove(); bulkLoader.invalidate(); });
  bulkLoader.invalidate();
  const drawn = [];
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { root: dom.el('div'), harness: null, retryTimer: null, loading: null, hash: null,
    draw(bulk) { drawn.push([this.loaded.result.snapshotHash, bulk.gui.snapshotHash]); this.root.replaceChildren(dom.el('section')); } });
  return { screen, net, drawn };
}

test('an answer that a later load overtook never draws, and its failure is not shown', async (t) => {
  const waiting = [];
  const { screen, net, drawn } = loadingScreen(t, (url) => (url.startsWith('/api/overview')
    ? new Promise((resolve, reject) => waiting.push({ resolve, reject }))
    : { result: {}, gui: { snapshotHash: 'h2' } }));
  const first = screen.show();
  await settled();
  const second = screen.show(true); // "model changed" while the first answer is on its way
  await settled();
  assert.equal(net.asked.filter((url) => url === '/api/overview').length, 2);
  waiting[1].resolve({ result: { snapshotHash: 'h2' }, gui: {} });
  await second;
  assert.deepEqual(drawn, [['h2', 'h2']]);
  waiting[0].resolve({ result: { snapshotHash: 'h1' }, gui: {} });
  await first;
  assert.deepEqual(drawn, [['h2', 'h2']], 'the late answer drew nothing');
  assert.deepEqual([screen.hash, screen.loaded.result.snapshotHash], ['h2', 'h2']);
  // A late failure leaves the screen as the later load drew it.
  const third = screen.show(true);
  await settled();
  const fourth = screen.show(true);
  await settled();
  waiting[3].resolve({ result: { snapshotHash: 'h2' }, gui: {} });
  await fourth;
  waiting[2].reject(new Error('network down'));
  await third;
  assert.equal(screen.root.querySelectorAll('.error').length, 0);
  assert.equal(screen.hash, 'h2');
});

test('"model changed" reads the overview and /api/bulk again and draws the new snapshot', async (t) => {
  let hash = 'h1';
  const { screen, net, drawn } = loadingScreen(t, (url) => (url.startsWith('/api/overview')
    ? { result: { snapshotHash: hash }, gui: {} } : { result: {}, gui: { snapshotHash: hash } }));
  await screen.show();
  assert.deepEqual(drawn, [['h1', 'h1']]);
  await screen.show();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const recent = '/api/find?kind=changes&limit=10'; // the recent changes card, once the grid is drawn
  const pending = '/api/pending'; // the pending-approval card, beside it
  // Shown again on the same snapshot: only the pending-approval card is read again (the design folder changes
  // without the model).
  assert.deepEqual(net.asked.slice(4), [pending]);
  // On the same snapshot (the ledger may be what changed) both are read again: the kept /api/bulk answer is not taken.
  screen.hash = null; // reloadAll of app.mjs, then overview.show(true)
  await screen.show(true);
  assert.deepEqual(net.asked, ['/api/overview', '/api/bulk', recent, pending, pending, '/api/overview', '/api/bulk', recent, pending]);
  hash = 'h2';
  screen.hash = null;
  await screen.show(true);
  assert.equal(net.asked.length, 13);
  assert.deepEqual(drawn, [['h1', 'h1'], ['h1', 'h1'], ['h2', 'h2']]);
});
