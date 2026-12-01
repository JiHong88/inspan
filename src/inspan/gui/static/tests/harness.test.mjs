// The harness band counts every ChangeSet, not the first page of /api/history, and its Apply stage opens
// a recent ChangeSet in Focus.
import assert from 'node:assert/strict';
import test from 'node:test';

import { HarnessBand, RECENT, changeTime, harnessStages, historyTotals } from '../harness.mjs';
import { focusLink } from '../overview.mjs';
import { CONTRACT as SOURCE } from './source-contract.mjs';
import { installDom } from './fake-dom.mjs';

const overview = {
  project: { approvalMode: 'balanced' }, counts: { nodes: 6, edges: 3 }, validation: { status: 'passed' },
  implementation: { artifacts: { files: 1, units: 0 }, drift: { status: 'clean' },
    coverage: { withImplements: 0, withConfirmedImplements: 0, implementationNodes: 2, specsWithPassingRun: 0, specNodes: 1 } },
};
const page = (n, total) => ({
  items: Array.from({ length: n }, (_, i) => ({ changeSetId: `chg_${i}`, approval: { status: 'approved' }, executionStatus: 'committed' })),
  total, offset: 0, limit: 100, hasMore: n < total,
});
const stages = (history) => Object.fromEntries(harnessStages({ overview, status: null, history, bulk: null }).map((s) => [s.id, s]));

test('approved and committed figures come from the totals over every ChangeSet, not the 100 on the page', () => {
  const response = { result: page(100, 111), gui: { counts: { total: 111, approved: 111, rejected: 0, committed: 110 } } };
  const by = stages(historyTotals(response));
  assert.equal(by.proposal.value, 111);
  assert.equal(by.approval.value, 111);
  assert.equal(by.apply.value, 110);
  assert.equal(by.approval.rejected, 0);
});

test('without totals a page that has more never reads as the whole: the count says "+"', () => {
  const by = stages(historyTotals({ result: page(100, 111) }));
  assert.equal(by.approval.value, '100+');
  assert.equal(by.apply.value, '100+');
  const whole = stages(historyTotals({ result: page(3, 3) }));
  assert.equal(whole.approval.value, 3, 'a complete page is an exact count');
});

test('the Apply stage lists the newest ChangeSets of the history page, and each opens its ChangeSet Focus', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const opened = [];
  const band = new HarnessBand(dom.el('section'), { onChange: (id) => opened.push(focusLink('change', id)) });
  const items = Array.from({ length: 9 }, (_, i) => ({ changeSetId: `chg_recent_${i}`, createdAt: `2026-11-1${i}T00:00:00Z`, approval: { status: 'approved' },
    executionStatus: 'committed', trigger: i % 3 ? { entity: 'external', targetId: `prop_${i}`, reason: i % 2 ? `batch ${i}` : null } : { entity: 'node', targetId: `n_${i}`, reason: null } }));
  band.render({ overview, status: null, history: { items, total: 9, hasMore: false, counts: null }, bulk: null });
  band.showStage('apply');
  const rows = band.box.querySelectorAll('.hrecent li');
  assert.equal(rows.length, RECENT, 'the newest RECENT of the page');
  assert.deepEqual(rows.map((li) => li.querySelector('button').textContent),
    items.slice(0, RECENT).map((c) => c.trigger.reason || c.trigger.targetId), 'the reason, else what the ChangeSet was triggered by');
  for (const li of rows) li.querySelector('button').click();
  assert.deepEqual(opened, items.slice(0, RECENT).map((c) => `#focus/change/${c.changeSetId}`));
  assert.equal(focusLink('change', 'chg_x'), SOURCE.values.addresses.change.replace('{id}', 'chg_x'), 'the address of the contract');
  // Without an opener (the band drawn alone) a ChangeSet is plain text.
  const plain = new HarnessBand(dom.el('section'));
  plain.render({ overview, status: null, history: { items, total: 9 }, bulk: null });
  plain.showStage('apply');
  assert.equal(plain.box.querySelectorAll('.hrecent button').length, 0);
  // Without a history page there is nothing to list.
  band.render({ overview, status: null, history: null, bulk: null });
  band.showStage('apply');
  assert.equal(band.box.querySelectorAll('.hrecent').length, 0);
});

test('test runs that could not be read and a ledger that could not be read are not shown as zero or absent', () => {
  const blind = { ...overview, implementation: { ...overview.implementation, testRuns: null } };
  const verify = harnessStages({ overview: blind, status: null, history: null, bulk: null }).find((s) => s.id === 'verify');
  assert.deepEqual([verify.value, verify.of, verify.runs, verify.tone], [null, undefined, 'not_checked', 'warn'], 'not "0 / 1"');
  const checked = { ...overview, implementation: { ...overview.implementation, testRuns: { records: 0 } } };
  const counted = harnessStages({ overview: checked, status: null, history: null, bulk: null }).find((s) => s.id === 'verify');
  assert.deepEqual([counted.value, counted.of, counted.runs], [0, 1, 'checked']);
  const input = (extra) => harnessStages({ overview, status: null, history: null, bulk: null, ...extra }).find((s) => s.id === 'input');
  assert.deepEqual([input({}).value, input({}).failed], [null, undefined], 'started without a ledger');
  assert.deepEqual([input({ bulkFailed: true }).value, input({ bulkFailed: true }).failed, input({ bulkFailed: true }).tone], [null, true, 'err']);
  const bulk = { result: { progress: { reflected: 2, total: 5 } } };
  assert.deepEqual([input({ bulk }).value, input({ bulk }).of, input({ bulk }).failed], [2, 5, undefined]);
});

test('the Apply stage and the recent card list a ChangeSet under one time: when it was recorded', () => {
  // b_095: createdAt 12:14:58Z and occurredAt 12:15:00Z read as 12:14 on the card and 12:15 on the band.
  const change = { changeSetId: 'chg_b095', createdAt: '2026-11-09T12:14:58Z', occurredAt: '2026-11-09T12:15:00Z' };
  assert.equal(changeTime(change), '2026-11-09T12:14:58Z');
  assert.equal(changeTime({ createdAt: '2026-11-09T12:14:58Z' }), '2026-11-09T12:14:58Z');
});
