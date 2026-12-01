import assert from 'node:assert/strict';
import test from 'node:test';

import { S } from '../i18n.mjs';
import * as ko from '../strings.ko.mjs';
import { CARD_ROWS, OverviewScreen } from '../overview.mjs';
import { installDom } from './fake-dom.mjs';

// The pairs the server counted (relations.suggestedPairs): bars on one scale, CARD_ROWS of them at most whatever the
// answer holds, the rest counted in one line.
function pairsScreen(t) {
  const dom = installDom();
  t.after(dom.remove);
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { layerNames: { L4: 'API' }, runsChecked: true, toast() {}, openNode() {}, openReview() {}, openList() {} });
  return screen;
}

test('suggested Edge bars are the server\'s pair counts, ten at most, with the rest counted in words', (t) => {
  const screen = pairsScreen(t);
  const pairs = Array.from({ length: 13 }, (_, i) => ({ from: 'L4', to: `L${i % 7}`, count: 40 - i }));
  const d = { relations: { totals: { suggested: 999 }, suggestedPairs: { pairs, morePairs: 2, moreEdges: 7 } } };
  const card = screen.suggestedCard(d);
  const values = card.querySelectorAll('.pairs .v').map((v) => v.textContent);
  assert.equal(values.length, CARD_ROWS, 'an answer with more pairs than a card draws is cut in the DOM');
  assert.deepEqual(values, pairs.slice(0, 10).map((p) => String(p.count)));
  const over = pairs.slice(10).reduce((n, p) => n + p.count, 0);
  assert.equal(card.querySelectorAll('p.note')[0].textContent, S.ov.issues.restPairs(3 + 2, over + 7));
  assert.equal(card.querySelector('h4').textContent.includes('999'), true, 'the head counts every suggested Edge');
  assert.equal(card.dataset.card, 'suggested');
  // No fold of pairs and no list of Edges: those are the Review tab's.
  assert.equal(card.querySelectorAll('details').length, 0);
  const few = screen.suggestedCard({ relations: { totals: { suggested: 3 }, suggestedPairs: { pairs: [{ from: 'L4', to: 'L4', count: 3 }], morePairs: 0, moreEdges: 0 } } });
  assert.deepEqual(few.querySelectorAll('.pairs .v').map((v) => v.textContent), ['3']);
  assert.equal(few.querySelectorAll('p.note').length, 1, 'no line of the rest when nothing is left');
  assert.equal(screen.suggestedCard({ relations: { totals: { suggested: 0 }, suggestedPairs: { pairs: [], morePairs: 0, moreEdges: 0 } } }), null);
});

test('the two controls for suggested Edges open the Review tab, where they are decided, and open no list', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const calls = { review: 0, lists: [] };
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { layerNames: {}, runsChecked: true, toast() {}, openNode() {},
    openReview: () => { calls.review += 1; }, openList: (query) => calls.lists.push(query) });
  const d = {
    layers: [{ layer: 'L1', nodes: [{ id: 'a' }, { id: 'b' }] }],
    relations: { totals: { confirmed: 3, suggested: 2, rejected: 0 }, suggestedPairs: { pairs: [{ from: 'L1', to: 'L1', count: 2 }], morePairs: 0, moreEdges: 0 },
      byType: {}, watchPaths: { withPaths: 0, total: 0 } },
    impact: { items: [], more: 0 }, options: { topImpact: 5 },
    checks: { qualityFindings: { warning: 0, info: 0 }, validationErrors: 0, validationWarnings: 0, cycles: [], isolatedNodes: 0, nodesWithoutContentSchema: 0 },
    validation: { foldedWarnings: 0, errors: [] }, quality: { status: 'checked' }, contentSchemas: { withoutSchema: 0 }, traces: { features: [], total: 0, gapped: 0 },
    items: { badRuns: 0, noTests: 0, noRun: 0, runsUnchecked: 0, noCode: 0, isolated: 0, withoutSchema: 0, quality: 0, findings: 0 },
    implementation: { nodes: [], tableRows: 0, layers: ['L5'], observations: { counts: {} }, drift: { status: 'clean' }, units: { status: 'not_checked' },
      artifacts: { files: 0, units: 0, filesWithUnits: 0 },
      coverage: { withImplements: 0, implementationNodes: 0, withConfirmedImplements: 0, specsWithVerifies: 0, specNodes: 0, specsWithConfirmedVerifies: 0 } },
  };
  // The card that counts the suggested Edges ends with "All in the Review tab ›" (no number: the Review tab
  // is not a list with a total). What stands before it says only that this tab changes nothing.
  const card = screen.suggestedCard(d);
  const button = card.querySelector('p.allrow button');
  assert.deepEqual([button.textContent, button.className, button.dataset.act], ['All in the Review tab ›', 'link', 'review']);
  assert.equal(ko.S.ov.allReview, '전체는 검토 탭에서 ›');
  assert.equal(card.querySelector('p.note').textContent, S.ov.issues.decideNote);
  for (const table of [S, ko.S]) assert.doesNotMatch(table.ov.issues.decideNote, /Proposal|update_edge/, 'no sentence says a Proposal is the only way any more');
  await button.click();
  assert.deepEqual(calls, { review: 1, lists: [] }, 'the card\'s link opens the Review tab');
  // The suggested number in the detailed figures.
  screen.data = d;
  const [relations] = screen.detailCards(d, { edges: null, impact: null, validate: null, artifacts: null });
  const suggested = relations.querySelectorAll('.stat-item').find((item) => item.querySelector('small').textContent === 'suggested');
  const number = suggested.querySelector('button');
  assert.ok(number, 'the number is a control while there are suggested Edges');
  assert.equal(number.textContent, '2');
  await number.click();
  assert.deepEqual(calls, { review: 2, lists: [] }, 'the number opens the Review tab too');
});
