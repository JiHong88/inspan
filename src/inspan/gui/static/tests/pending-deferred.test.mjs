// The deferred-review section of the pending card (pending.mjs deferredSection, gui_deferred): changes applied under
// approval.deferReview that wait for the person, with [Accept], [Accept all up to here] and [Roll back].
import assert from 'node:assert/strict';
import test from 'node:test';

import { deferredSection, hasPending, pendingCard } from '../pending.mjs';
import { S } from '../i18n.mjs';
import { installDom } from './fake-dom.mjs';

// What `deferred` of /api/pending (and the result of /api/deferred) carries.
function block({ items, total, open, maxOpen = 25, enabled = true } = {}) {
  const shown = items ?? [
    { changeSetId: 'chg_old', appliedAt: '2026-11-20T09:00:00Z', summary: 'Link Task to List', reasons: ['Balanced: creates or confirms a confirmed relation'],
      counts: { 'edge.create': 1 }, operationCount: 1, impactCount: 0, rollback: { state: 'blocked', blockedBy: ['chg_new'] } },
    { changeSetId: 'chg_new', appliedAt: '2026-11-21T09:00:00Z', summary: '', reasons: ['Balanced: leaves impact candidates to review (see impactAnalysis.causes)'],
      counts: { 'node.update': 1 }, operationCount: 1, impactCount: 2, rollback: { state: 'available' } },
  ];
  return { enabled, open: open ?? shown.length, maxOpen, total: total ?? shown.length, items: shown };
}

const setup = (t) => {
  const dom = installDom();
  t.after(dom.remove);
  return dom;
};

test('nothing deferred: no section; a deferred change alone draws the card', (t) => {
  setup(t);
  assert.equal(deferredSection(null), null);
  assert.equal(deferredSection(block({ items: [], total: 0, open: 0 })), null);
  const answer = { result: { items: [], total: 0, skipped: [], skippedCounts: {}, cut: false, reviewOpen: 0, deferred: block() },
    gui: { edit: false } };
  assert.equal(hasPending(answer), true);
  const card = pendingCard(answer);
  assert.ok(card.querySelector('.pend-deferred'), 'the section is in the card');
  assert.equal(card.querySelector('.pend-deferred h5').textContent, S.pending.deferred.title(2, 25));
});

test('each row: its summary (else its ChangeSet), the counts, why a person looks, and why a rollback waits', (t) => {
  setup(t);
  const box = deferredSection(block(), { edit: false });
  const rows = box.querySelectorAll('ul.pend-list > li');
  assert.equal(rows.length, 2);
  assert.equal(rows[0].querySelector('.pend-head b').textContent, 'Link Task to List');
  assert.equal(rows[1].querySelector('.pend-head b').textContent, 'chg_new');
  assert.ok(rows[1].querySelector('.pend-what').textContent.includes(S.pending.deferred.what(1, 2)));
  assert.equal(rows[0].querySelector('.pend-why li').textContent, 'Balanced: creates or confirms a confirmed relation');
  assert.ok([...rows[0].querySelectorAll('p.note')].some((p) => p.textContent === S.pending.deferred.blocked(['chg_new'])));
  // Read-only: no button, the terminal line instead; the code warning always.
  assert.equal(box.querySelectorAll('button').length, 0);
  const notes = [...box.querySelectorAll('p.note')].map((p) => p.textContent);
  assert.ok(notes.includes(S.pending.deferred.readOnly));
  assert.ok(notes.includes(S.pending.deferred.code));
});

test('accept posts the ChangeSet; accept all up to here posts the oldest ones down to the row', async (t) => {
  setup(t);
  const posted = [];
  const done = [];
  const post = async (kind, body) => {
    posted.push([kind, body]);
    return { result: { records: body.changeSetIds.map((id) => ({ changeSetId: id })) } };
  };
  const box = deferredSection(block(), { edit: true, post, onDone: (kind) => done.push(kind) });
  const rows = box.querySelectorAll('ul.pend-list > li');
  assert.equal(rows[0].querySelector('[data-act="accept-up-to"]'), null, 'the oldest row has no "up to here"');
  await rows[0].querySelector('[data-act="accept"]').click();
  await rows[1].querySelector('[data-act="accept-up-to"]').click();
  assert.deepEqual(posted, [['accept', { changeSetIds: ['chg_old'] }], ['accept', { changeSetIds: ['chg_old', 'chg_new'] }]]);
  assert.deepEqual(done, ['accept', 'accept']);
  assert.equal(box.querySelector('.pend-status p').textContent, S.pending.deferred.accepted(2));
});

test('roll back is off while later changes block it, and needs a reason; the prepared file is named', async (t) => {
  setup(t);
  const posted = [];
  const post = async (kind, body) => {
    posted.push([kind, body]);
    return { result: { name: 'design/rollback-new.prepared.json' } };
  };
  const box = deferredSection(block(), { edit: true, post });
  const rows = box.querySelectorAll('ul.pend-list > li');
  assert.equal(rows[0].querySelector('[data-act="rollback"]').disabled, true);
  const button = rows[1].querySelector('[data-act="rollback"]');
  assert.equal(button.disabled, false);
  await button.click();
  assert.deepEqual(posted, [], 'no reason: nothing is posted');
  assert.equal(box.querySelector('.pend-status p').textContent, S.pending.deferred.needReason);
  box.querySelector('input.pend-reason').value = 'wrong relation';
  await button.click();
  assert.deepEqual(posted, [['rollback', { changeSetId: 'chg_new', reason: 'wrong relation' }]]);
  assert.equal(box.querySelector('.pend-status p').textContent, S.pending.deferred.prepared('design/rollback-new.prepared.json'));
});

test('a refused decision shows the error; deferred review turned off is said', async (t) => {
  setup(t);
  const post = async () => {
    throw Object.assign(new Error('accepted already'), { status: 409, code: 'ALREADY_REVIEWED' });
  };
  const box = deferredSection(block({ enabled: false, maxOpen: null }), { edit: true, post });
  assert.ok([...box.querySelectorAll('p.note')].some((p) => p.textContent === S.pending.deferred.off));
  assert.equal(box.querySelector('h5').textContent, S.pending.deferred.title(2, null));
  await box.querySelector('[data-act="accept"]').click();
  assert.ok(box.querySelector('.pend-status .error'));
});
