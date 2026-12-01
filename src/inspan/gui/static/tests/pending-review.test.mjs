// The review panel of the pending-approval card (pending-review.mjs): one request in full (GET /api/pending/item),
// then the person's own decision: [Approve and apply] / [Apply] / [Reject], one question, one POST, the result.
import assert from 'node:assert/strict';
import test from 'node:test';

import { ApiError } from '../api.mjs';
import { pendingCard, PendingSlot } from '../pending.mjs';
import { PendingReview, refusalWords, warningRow } from '../pending-review.mjs';
import { S, errorMessage } from '../i18n.mjs';
import { installDom } from './fake-dom.mjs';

const R = S.pending.panel;
const HASH = 'abcd1234'.padEnd(64, '0');
const NAME = 'design/pay.prepared.json';

function listing(items) {
  const shown = items ?? [{ path: '/work/app/design/pay.prepared.json', name: NAME, preparedAt: '2026-11-16T09:30:00Z',
    summary: 'Add payment failure handling', proposalId: 'prop_pay', changeSetId: 'chg_pay', hash8: 'abcd1234',
    counts: { 'node.create': 1 }, impactCount: 1, approvalRequired: true,
    command: "inspan apply '/work/app/design/pay.prepared.json' --approve --approval '/work/app/design/pay.approval.json' --project '/work/app'" }];
  return { result: { items: shown, total: shown.length, skipped: [], skippedCounts: {}, cut: false, reviewOpen: 0, folder: '/work/app/design' },
    gui: { snapshotHash: 'h1', generation: 1, edit: true } };
}

// What /api/pending/item answers (gui_approve.item_payload).
function item({ required = true, canAct = true, blockedBy = null, edit = true, approver = 'Kim', file = null, hash = HASH, canReject = canAct } = {}) {
  return { result: { name: NAME, path: '/work/app/design/pay.prepared.json', preparedAt: '2026-11-16T09:30:00Z',
    summary: 'Add payment failure handling', proposalId: 'prop_pay', changeSetId: 'chg_pay', requestHash: hash, hash8: hash.slice(0, 8),
    lines: ['What you approve:'], counts: { 'node.create': 1 }, operations: ['add Node PAY-001 "Payment failure"'], operationCount: 1,
    approval: { required, mode: 'strict', reasons: required ? ['layer L1 is in strict mode'] : [], riskFlags: [] },
    impacts: [{ nodeId: 'n_ux_005', name: 'UX-005 "Case screen"', decision: 'review', reason: 'depends on it' }], impactCount: 1,
    warnings: [], warningCount: 0, lifecycleChanges: [],
    approvalFile: file || { path: '/work/app/design/pay.approval.json', state: 'absent', reusable: false },
    canAct, blockedBy, canReject, approver: canAct ? approver : null,
    command: "inspan apply '/work/app/design/pay.prepared.json' --approve --project '/work/app'", cut: false },
  gui: { snapshotHash: 'h1', generation: 1, edit } };
}

// A card drawn by a stand-in owner, the way the Overview and Home draw it. `answer` may be a list: the answers of
// the reads in turn (the last one stays).
function harness(t, { answer = item(), post, list = listing() } = {}) {
  const dom = installDom();
  t.after(dom.remove);
  const box = dom.el('div');
  dom.document.body.append(box);
  const calls = { read: [], post: [], done: [], refresh: 0 };
  const owner = { list };
  const review = new PendingReview({
    read: async (name) => { calls.read.push(name); return Array.isArray(answer) ? answer[Math.min(calls.read.length, answer.length) - 1] : answer; },
    post: post || (async (action, body) => { calls.post.push([action, body]);
      return { result: action === 'reject' ? { changeSetId: 'chg_pay', status: 'rejected', approvalPath: '/work/app/design/pay.approval.json', rejectedBy: body.rejectedBy }
        : { changeSetId: 'chg_pay', status: 'applied', transactionId: 'tx_1', approvalRequired: true, approvalPath: '/work/app/design/pay.approval.json',
          approvalReused: false, approvedBy: body.approvedBy }, gui: { snapshotHash: 'h2', generation: 2, edit: true } }; }),
    redraw: () => { box.replaceChildren(); const card = pendingCard(owner.list, { review }); if (card) box.append(card); },
    onDone: (action, payload) => { calls.done.push([action, payload.gui.snapshotHash]); owner.list = listing([]); },
    onRefresh: () => { calls.refresh += 1; },
  });
  review.redraw();
  const $ = (selector) => box.querySelector(selector);
  const act = (name) => box.querySelector(`[data-act="${name}"]`);
  return { dom, box, review, calls, owner, $, act };
}

test('[Review] opens the panel under its request: the whole request, the name prefilled, and the two buttons', async (t) => {
  const { review, calls, $, act, dom } = harness(t);
  const button = act(`review:${NAME}`);
  assert.equal(button.textContent, R.open);
  assert.equal(button.getAttribute('aria-expanded'), 'false');
  await review.open(NAME);
  assert.deepEqual(calls.read, [NAME]);
  assert.equal(act(`review:${NAME}`).getAttribute('aria-expanded'), 'true');
  const panel = $('section.pend-review');
  assert.equal(panel.getAttribute('aria-labelledby'), 'pend-review-title');
  assert.equal($('#pend-review-title').textContent, R.title('abcd1234'));
  assert.equal(dom.document.activeElement, $('#pend-review-title'), 'the heading takes the keyboard');
  assert.ok(panel.textContent.includes('chg_pay') && panel.textContent.includes(HASH));
  assert.ok(panel.textContent.includes(R.required) && panel.textContent.includes('layer L1 is in strict mode'));
  assert.ok(panel.textContent.includes('add Node PAY-001 "Payment failure"'));
  assert.ok(panel.textContent.includes('UX-005 "Case screen"'));
  assert.equal(act('approver').value, 'Kim');
  assert.equal(act('apply').textContent, R.approveApply);
  assert.equal(act('reject').textContent, R.reject);
  assert.equal(calls.post.length, 0, 'opening decides nothing');
  await review.open(NAME);
  assert.equal($('section.pend-review'), null, 'a second press closes it');
});

test('approve and apply: one plain question names the approver, the ChangeSet and the hash; yes posts once and shows the result', async (t) => {
  const { review, calls, $, act, box } = harness(t);
  await review.open(NAME);
  act('approver').value = '  Lee  ';
  await act('approver').fire('input');
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApprove('Lee', 'chg_pay', 'abcd1234'));
  assert.equal(calls.post.length, 0, 'the question comes first');
  await act('yes').click();
  assert.deepEqual(calls.post, [['apply', { path: NAME, requestHash: HASH, approvedBy: 'Lee' }]]);
  assert.deepEqual(calls.done, [['apply', 'h2']]);
  review.redraw();
  const done = box.querySelector('.pend-done');
  assert.equal(done.getAttribute('role'), 'status');
  assert.ok(done.classList.contains('fresh'), 'a draw right after the decision carries the arrival sheen');
  review.done.at -= 5000;
  review.redraw();
  assert.equal(box.querySelector('.pend-done').classList.contains('fresh'), false, 'a draw after it ran does not replay it');
  assert.ok(done.textContent.includes(R.applied('chg_pay')));
  assert.ok(done.textContent.includes(R.approvalAt('/work/app/design/pay.approval.json')));
  assert.equal($('section.pend-review'), null, 'the panel is closed');
  act('done').click();
  assert.equal(box.querySelector('.pend-done'), null);
});

test('a request without required approval: [Apply], its own question, and no name in the body', async (t) => {
  const { review, calls, $, act } = harness(t, { answer: item({ required: false }) });
  await review.open(NAME);
  assert.equal(act('apply').textContent, R.apply);
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApply('chg_pay', 'abcd1234'));
  await act('yes').click();
  assert.deepEqual(calls.post, [['apply', { path: NAME, requestHash: HASH }]]);
});

test('no name: nothing is asked or posted, and the panel says to type one; [Cancel] and Esc close the question', async (t) => {
  const { review, calls, $, act, dom } = harness(t, { answer: item({ approver: '' }) });
  await review.open(NAME);
  act('apply').click();
  assert.equal($('.pend-rnotice').textContent, R.noName);
  assert.equal($('.pend-ask'), null);
  act('approver').value = 'Kim';
  await act('approver').fire('input');
  act('apply').click();
  act('no').click();
  assert.equal($('.pend-ask'), null);
  assert.equal(dom.document.activeElement, act('apply'), '[Cancel] gives the keyboard back to the button that asked');
  act('reject').click();
  assert.ok($('.pend-ask'));
  await $('section.pend-review').fire('keydown', { key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal($('.pend-ask'), null, 'Esc answers the question with [Cancel]');
  await $('section.pend-review').fire('keydown', { key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal($('section.pend-review'), null, 'Esc again closes the panel');
  assert.equal(dom.document.activeElement, act(`review:${NAME}`), 'the keyboard goes back to [Review]');
  assert.equal(calls.post.length, 0);
});

test('reject: the name and the reason go with it, and the result says the model did not change', async (t) => {
  const { review, calls, $, act, box } = harness(t);
  await review.open(NAME);
  act('reject').click();
  assert.equal($('.pend-ask').textContent, R.askReject('Kim', 'abcd1234'));
  act('reason').value = 'Not this quarter';
  await act('reason').fire('input');
  await act('yes').click();
  assert.deepEqual(calls.post, [['reject', { path: NAME, requestHash: HASH, rejectedBy: 'Kim', reason: 'Not this quarter' }]]);
  assert.deepEqual(calls.done, [['reject', 'h2']]);
  review.redraw();
  assert.ok(box.querySelector('.pend-done').textContent.includes(R.rejected('chg_pay')));
});

test('a refusal (409) is said and the card is read again; one of a request that left the list stands at the top', async (t) => {
  const refuse = async () => { throw new ApiError(409, 'NOT_PENDING', 'no longer waits', { code: 'NOT_PENDING', reason: 'stale' }); };
  const { review, calls, $, act, owner, box } = harness(t, { post: refuse });
  await review.open(NAME);
  act('apply').click();
  await act('yes').click();
  assert.equal(calls.refresh, 1);
  const words = R.refused.NOT_PENDING(S.pending.reasons.stale);
  assert.equal($('.pend-rnotice').textContent, words);
  assert.equal($('.pend-rnotice').getAttribute('role'), 'alert');
  assert.equal(refusalWords({ code: 'REQUEST_CHANGED' }), R.refused.REQUEST_CHANGED);
  assert.equal(refusalWords({ code: 'STORE_BUSY', message: 'x' }), errorMessage('STORE_BUSY', 'x'), 'a code without words of its own: the page\'s message');
  owner.list = listing([]); // the read again no longer lists it
  review.redraw();
  const top = box.querySelector('.pend-done');
  assert.equal(top.textContent, words);
  assert.equal(top.getAttribute('role'), 'alert');
});

test('a server started with --read-only and a repair request keep the line to copy and show no button', async (t) => {
  const { review, $, act } = harness(t, { answer: item({ edit: false }) });
  await review.open(NAME);
  assert.equal(act('apply'), null);
  assert.equal(act('reject'), null);
  assert.ok($('section.pend-review').textContent.includes(R.readOnly));
  assert.ok($('section.pend-review button.cli'));
  const repair = harness(t, { answer: item({ canAct: false, blockedBy: 'repair' }) });
  await repair.review.open(NAME);
  assert.equal(repair.act('apply'), null);
  assert.ok(repair.$('section.pend-review').textContent.includes(R.blocked.repair));
});

test('an approval a person already left there is named and used', async (t) => {
  const file = { path: '/work/app/design/pay.approval.json', state: 'approved', reusable: true, sameRequest: true,
    approvedBy: 'Lee', approvedVia: 'interactive_tty', approvedAt: '2026-11-17T00:00:00Z' };
  const { review, calls, $, act } = harness(t, { answer: item({ file }) });
  await review.open(NAME);
  assert.ok($('section.pend-review').textContent.includes(R.existing('Lee', S.focus.approval.via.interactive_tty)));
  act('approver').value = '';
  await act('approver').fire('input');
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApply('chg_pay', 'abcd1234'), 'no new approval: nothing to name');
  await act('yes').click();
  assert.deepEqual(calls.post, [['apply', { path: NAME, requestHash: HASH }]]);
});

test("Home's slot draws [Review] and reads the card again after a decision", async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const reads = [listing(), listing([])];
  const applied = [];
  const slot = new PendingSlot({ read: async () => reads.shift() || listing([]), onApplied: (hash) => applied.push(hash),
    review: { read: async () => item(), post: async () => ({ result: { changeSetId: 'chg_pay', status: 'applied', approvalPath: null, approvalReused: false },
      gui: { snapshotHash: 'h9' } }) } });
  await slot.read();
  const box = slot.element();
  assert.ok(box.querySelector(`[data-act="review:${NAME}"]`));
  await slot.review.open(NAME);
  box.querySelector('[data-act="apply"]').click();
  await box.querySelector('[data-act="yes"]').click();
  await new Promise((resolve) => { setImmediate(resolve); });
  assert.deepEqual(applied, ['h9']);
  assert.equal(box.hidden, false, 'the result keeps the card on screen while nothing else waits');
  assert.ok(box.querySelector('.pend-done').textContent.includes(R.applied('chg_pay')));
  assert.ok(box.querySelector('.pend-done').textContent.includes(R.noApproval));
});

test('the name asked is the name recorded: while the question is open the name field is readonly and keeps nothing', async (t) => {
  const { review, calls, $, act } = harness(t);
  await review.open(NAME);
  act('approver').value = 'Lee';
  await act('approver').fire('input');
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApprove('Lee', 'chg_pay', 'abcd1234'));
  assert.equal(act('approver').getAttribute('readonly'), '', 'the name is not edited under the question');
  assert.equal(act('approver').value, 'Lee');
  act('approver').value = 'Mallory'; // typed anyway (a stand-in page does not stop it)
  await act('approver').fire('input');
  await act('yes').click();
  assert.deepEqual(calls.post, [['apply', { path: NAME, requestHash: HASH, approvedBy: 'Lee' }]]);
  // A rejection the same way, and an emptied field does not take the name away.
  const other = harness(t);
  await other.review.open(NAME);
  other.act('reject').click();
  other.act('approver').value = '';
  await other.act('approver').fire('input');
  await other.act('yes').click();
  assert.deepEqual(other.calls.post, [['reject', { path: NAME, requestHash: HASH, rejectedBy: 'Kim' }]]);
  // [Cancel] gives the field back to typing.
  const third = harness(t);
  await third.review.open(NAME);
  third.act('apply').click();
  third.act('no').click();
  assert.equal(third.act('approver').getAttribute('readonly'), null);
});

test('a request prepared again (409 REQUEST_CHANGED): the open panel reads it again and the next yes posts its new hash', async (t) => {
  const NEW = 'ffff0000'.padEnd(64, '1');
  const posts = [];
  const post = async (action, body) => {
    posts.push([action, body]);
    if (posts.length === 1) throw new ApiError(409, 'REQUEST_CHANGED', 'changed', { code: 'REQUEST_CHANGED', requestHash: NEW });
    return { result: { changeSetId: 'chg_pay', status: 'applied', approvalPath: null, approvalReused: false }, gui: { snapshotHash: 'h2' } };
  };
  const { review, calls, $, act, dom } = harness(t, { answer: [item(), item({ hash: NEW })], post });
  await review.open(NAME);
  act('approver').value = 'Lee';
  await act('approver').fire('input');
  act('apply').click();
  await act('yes').click();
  assert.deepEqual(calls.read, [NAME, NAME], 'the panel read the request again');
  assert.equal($(`#pend-review-title`).textContent, R.title('ffff0000'));
  assert.equal($('.pend-rnotice').textContent, R.refused.REQUEST_CHANGED, 'the refusal stays said');
  assert.equal(dom.document.activeElement, $('.pend-rnotice'));
  assert.equal(act('approver').value, 'Lee', 'the name typed stays');
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApprove('Lee', 'chg_pay', 'ffff0000'));
  await act('yes').click();
  assert.deepEqual(posts[1], ['apply', { path: NAME, requestHash: NEW, approvedBy: 'Lee' }]);
});

test('an apply that failed after its approval was recorded: the panel reads the request again and uses that approval', async (t) => {
  const file = { path: '/work/app/design/pay.approval.json', state: 'approved', reusable: true, sameRequest: true,
    approvedBy: 'Kim', approvedVia: 'gui', approvedAt: '2026-11-17T00:00:00Z' };
  const busy = async () => { throw new ApiError(423, 'STORE_BUSY', 'held', { code: 'STORE_BUSY', approvalPath: file.path }); };
  const { review, calls, $, act } = harness(t, { answer: [item(), item({ file })], post: busy });
  await review.open(NAME);
  act('apply').click();
  await act('yes').click();
  assert.equal(calls.read.length, 2);
  assert.ok($('section.pend-review').textContent.includes(R.existing('Kim', S.focus.approval.via.gui)));
  act('apply').click();
  assert.equal($('.pend-ask').textContent, R.askApply('chg_pay', 'abcd1234'), 'no new approval is asked for');
  // A refusal of a request that no longer waits does not read it again: the card's read takes it away.
  const gone = harness(t, { post: async () => { throw new ApiError(409, 'NOT_PENDING', 'x', { code: 'NOT_PENDING', reason: 'applied' }); } });
  await gone.review.open(NAME);
  gone.act('apply').click();
  await gone.act('yes').click();
  assert.equal(gone.calls.read.length, 1);
});

test("Home's and the Overview's panels have ids of their own, and the keyboard stays on the card when it is read again", async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const reads = [listing(), listing([]), listing([])];
  const home = new PendingSlot({ read: async () => reads.shift() || listing([]),
    review: { read: async () => item(), post: async () => ({ result: { changeSetId: 'chg_pay', status: 'applied', approvalPath: null, approvalReused: false },
      gui: { snapshotHash: 'h9' } }) } });
  dom.document.body.append(home.element());
  const other = new PendingSlot({ read: async () => listing(), review: { read: async () => item(), idPrefix: 'ov-' } });
  dom.document.body.append(other.element());
  await home.read();
  await other.read();
  await home.review.open(NAME);
  await other.review.open(NAME);
  const box = home.element();
  const panel = box.querySelector('section.pend-review');
  assert.equal(panel.id, 'hm-pend-review');
  assert.equal(panel.getAttribute('aria-labelledby'), 'hm-pend-review-title');
  assert.ok(box.querySelector('#hm-pend-review-title'));
  assert.equal(box.querySelector('label.pend-field').getAttribute('for'), 'hm-pend-approver');
  assert.equal(box.querySelector(`[data-act="review:${NAME}"]`).getAttribute('aria-controls'), 'hm-pend-review');
  assert.equal(other.element().querySelector('section.pend-review').id, 'ov-pend-review');
  box.querySelector('[data-act="apply"]').click();
  assert.equal(box.querySelector('[data-act="yes"]').getAttribute('aria-describedby'), 'hm-pend-ask');
  assert.ok(box.querySelector('#hm-pend-ask'));
  await box.querySelector('[data-act="yes"]').click();
  await new Promise((resolve) => { setImmediate(resolve); });
  assert.equal(dom.document.activeElement, box.querySelector('[data-act="done"]'), 'the card read again keeps the keyboard on the result');
  await home.read();
  assert.equal(dom.document.activeElement, box.querySelector('[data-act="done"]'));
});

test('a refusal keeps the keyboard on what it said when the card is read again', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const slot = new PendingSlot({ read: async () => listing(),
    review: { read: async () => item(), post: async () => { throw new ApiError(409, 'APPROVAL_EXISTS', 'x', { code: 'APPROVAL_EXISTS' }); } } });
  dom.document.body.append(slot.element());
  await slot.read();
  await slot.review.open(NAME);
  const box = slot.element();
  box.querySelector('[data-act="apply"]').click();
  await box.querySelector('[data-act="yes"]').click();
  await new Promise((resolve) => { setImmediate(resolve); });
  await slot.read();
  assert.equal(dom.document.activeElement, box.querySelector('.pend-rnotice'));
  assert.equal(box.querySelector('.pend-rnotice').textContent, R.refused.APPROVAL_EXISTS);
});

test('[Reject] is left out when the approval file place holds a record: it is never overwritten', async (t) => {
  const file = { path: '/work/app/design/pay.approval.json', state: 'approved', reusable: true, sameRequest: true,
    approvedBy: 'Lee', approvedVia: 'interactive_tty', approvedAt: '2026-11-17T00:00:00Z' };
  const { review, act, $ } = harness(t, { answer: item({ file, canReject: false }) });
  await review.open(NAME);
  assert.ok(act('apply'), 'applying with that approval is still offered');
  assert.equal(act('reject'), null);
  assert.ok($('section.pend-review').textContent.includes(R.existing('Lee', S.focus.approval.via.interactive_tty)));
  // A request that needs no approval, with an approval record there: said in words, no [Reject].
  const plain = harness(t, { answer: item({ required: false, file, canReject: false }) });
  await plain.review.open(NAME);
  assert.equal(plain.act('reject'), null);
  assert.ok(plain.$('section.pend-review').textContent.includes(R.unused));
  const other = harness(t, { answer: item({ required: false, file: { path: file.path, state: 'other', reusable: false }, canReject: false }) });
  await other.review.open(NAME);
  assert.equal(other.act('reject'), null);
  assert.ok(other.$('section.pend-review').textContent.includes(R.occupied), 'why there is no [Reject]');
});

test('an IMPORTANT_CHANGE warning (a value marked important) is labelled; other warnings stay as Core said them', async (t) => {
  const marked = 'IMPORTANT_CHANGE: DOM-006 /content/rules/0: "a" -> "b" (important: "keep it"); only the person approves a change of it';
  const answer = item();
  answer.result.warnings = [marked, 'another warning'];
  answer.result.warningCount = 2;
  const { review, $ } = harness(t, { answer });
  await review.open(NAME);
  const strong = $('section.pend-review strong');
  assert.equal(strong.textContent, R.importantChange);
  assert.ok($('section.pend-review').textContent.includes('DOM-006 /content/rules/0: "a" -> "b" (important: "keep it")'));
  assert.ok(!$('section.pend-review').textContent.includes('IMPORTANT_CHANGE'));
  assert.equal(warningRow('another warning'), 'another warning');
});
