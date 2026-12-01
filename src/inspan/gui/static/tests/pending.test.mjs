// The pending-approval card at the top of the Overview (pending.mjs): GET /api/pending (gui_pending), read-only, drawn
// while a prepared request or an open review batch waits, each request with the one line a person copies.
import assert from 'node:assert/strict';
import test from 'node:test';

import { OverviewScreen } from '../overview.mjs';
import { PendingSlot, countWords, hasPending, pendingCard, readPending, stackCards } from '../pending.mjs';
import { S } from '../i18n.mjs';
import { installDom, installFetch } from './fake-dom.mjs';

const APPROVE = "inspan apply '/work/app/design/pay.prepared.json' --approve --approval '/work/app/design/pay.approval.json' --project '/work/app'";
const APPLY = "inspan apply '/work/app/design/sub/notes.prepared.json' --project '/work/app'";

// What /api/pending answers (gui_pending.pending_payload).
function answer({ items, total, reviewOpen = 0, skipped = [], skippedCounts = {}, cut = false } = {}) {
  const shown = items ?? [
    { path: '/work/app/design/pay.prepared.json', name: 'design/pay.prepared.json', preparedAt: '2026-11-16T09:30:00Z',
      summary: '결제 실패 처리를 추가한다', proposalId: 'prop_pay', changeSetId: 'chg_pay', hash8: 'abcd1234',
      counts: { 'node.create': 1, 'edge.create': 2 }, impactCount: 3, approvalRequired: true, command: APPROVE },
    { path: '/work/app/design/sub/notes.prepared.json', name: 'design/sub/notes.prepared.json', preparedAt: '2026-11-15T09:30:00Z',
      summary: '', proposalId: null, changeSetId: 'chg_notes', hash8: 'ffff0000',
      counts: { 'node.update': 1 }, impactCount: 0, approvalRequired: false, command: APPLY },
  ];
  return { result: { items: shown, total: total ?? shown.length, skipped, skippedCounts, cut, reviewOpen, folder: '/work/app/design' },
    gui: { snapshotHash: 'h1', generation: 1 } };
}

const setup = (t) => {
  const dom = installDom();
  t.after(dom.remove);
  return dom;
};

test('the counts of a request are said in words, in the order the server sent them; a kind without words keeps its name', (t) => {
  setup(t);
  assert.equal(countWords({ 'node.create': 2, 'edge.create': 3 }), [S.pending.count(S.pending.kinds['node.create'], 2),
    S.pending.count(S.pending.kinds['edge.create'], 3)].join(' · '));
  assert.equal(countWords({ 'trash.repair': 1 }), S.pending.count('trash.repair', 1));
  assert.equal(countWords(null), '');
});

test('nothing waits: no card; a request, an open review batch or a failed read: a card', (t) => {
  setup(t);
  assert.equal(pendingCard(answer({ items: [] })), null);
  assert.equal(pendingCard(null), null);
  assert.equal(hasPending(answer({ items: [], reviewOpen: 2 })), true);
  assert.equal(hasPending({ error: { code: 'NETWORK', message: 'x' } }), true);
  const failed = pendingCard({ error: { code: 'NETWORK', message: 'x' } });
  assert.equal(failed.querySelector('h4 span').textContent, S.pending.title);
  assert.equal(failed.querySelectorAll('.error').length, 1);
});

test('each request: its summary (else its file), when and where, the counts and approval, and the one line to copy', (t) => {
  setup(t);
  const opened = [];
  const box = pendingCard(answer({ total: 5, reviewOpen: 1 }), { openReview: () => opened.push('review') });
  assert.equal(box.querySelector('h4 span').textContent, S.pending.title);
  assert.equal(box.querySelector('h4 .sub').textContent, S.pending.sub(5));
  const rows = box.querySelectorAll('ul.pend-list > li');
  assert.equal(rows.length, 2);
  assert.equal(rows[0].querySelector('.pend-head b').textContent, '결제 실패 처리를 추가한다');
  assert.equal(rows[1].querySelector('.pend-head b').textContent, 'design/sub/notes.prepared.json', 'no summary: the file names it');
  const what = rows[0].querySelector('.pend-what').textContent;
  assert.ok(what.startsWith(countWords({ 'node.create': 1, 'edge.create': 2 })), what);
  assert.ok(what.includes(S.pending.required) && what.includes(S.pending.impacts(3)), what);
  assert.ok(rows[1].querySelector('.pend-what').textContent.includes(S.pending.notRequired));
  // The line is copied whole; the button shows it without --project, as every command of the page.
  const buttons = box.querySelectorAll('button.cli');
  assert.equal(buttons.length, 2);
  assert.ok(buttons[0].title.endsWith(APPROVE));
  assert.equal(buttons[0].textContent, APPROVE.replace(" --project '/work/app'", ''));
  assert.equal(rows[0].querySelector('.pend-run .note').textContent, S.pending.runApprove('abcd1234'));
  assert.equal(rows[1].querySelector('.pend-run .note').textContent, S.pending.runApply);
  assert.ok([...box.querySelectorAll('p.note')].some((p) => p.textContent === S.pending.more(3)), 'the requests past the shown ones are counted');
  const review = [...box.querySelectorAll('button.link')].find((b) => b.textContent === S.pending.review(1));
  review.click();
  assert.deepEqual(opened, ['review']);
});

test('the files left out are counted by reason and named; applied ones are neither', (t) => {
  setup(t);
  const box = pendingCard(answer({ skipped: [{ path: '/work/app/design/old.prepared.json', reason: 'stale' }],
    skippedCounts: { applied: 4, stale: 1, changed: 0 }, cut: true }));
  const fold = box.querySelector('details.pend-skipped');
  assert.equal(fold.querySelector('summary').textContent, S.pending.skipped(1));
  assert.ok(fold.querySelector('li').textContent.endsWith(S.pending.reasons.stale));
  assert.ok([...box.querySelectorAll('p.note')].some((p) => p.textContent === S.pending.cut));
  const quiet = pendingCard(answer({ skippedCounts: { applied: 4 } }));
  assert.equal(quiet.querySelectorAll('details').length, 0);
});

test('a folder read only in part draws the card with nothing listed and the line that says so; stale files alone draw nothing', (t) => {
  setup(t);
  const partial = answer({ items: [], skippedCounts: { applied: 100 }, cut: true });
  assert.equal(hasPending(partial), true, 'a request may wait in the part not read');
  const box = pendingCard(partial);
  assert.equal(box.querySelector('h4 .sub').textContent, S.pending.noneChecked);
  assert.equal(box.querySelectorAll('ul.pend-list').length, 0);
  assert.ok([...box.querySelectorAll('p.note')].some((p) => p.textContent === S.pending.cut));
  // A superseded request stays stale in the folder for good: it alone is no reason for the card.
  assert.equal(hasPending(answer({ items: [], skippedCounts: { stale: 3, changed: 1 } })), false);
  assert.equal(pendingCard(answer({ items: [], skippedCounts: { stale: 3 } })), null);
  // With requests listed the sub-line counts them, cut or not.
  assert.equal(pendingCard(answer({ cut: true })).querySelector('h4 .sub').textContent, S.pending.sub(2));
});

test('the Overview draws the card in its first place and hides the place when nothing waits', async (t) => {
  const dom = setup(t);
  let reply = answer();
  const net = installFetch((url) => (url === '/api/pending' ? reply : { result: null }));
  t.after(net.remove);
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { pendingBox: dom.el('div'), toast: () => {}, openReview: () => {} });
  screen.pendingBox.hidden = true;
  await screen.loadPending();
  assert.deepEqual(net.asked, ['/api/pending']);
  assert.equal(screen.pendingBox.hidden, false);
  assert.equal(screen.pendingBox.querySelectorAll('ul.pend-list > li').length, 2);
  reply = answer({ items: [] });
  await screen.loadPending();
  assert.equal(screen.pendingBox.hidden, true);
  assert.equal(screen.pendingBox.childElementCount, 0);
  // A later load's answer wins: an answer that arrives late is dropped.
  reply = answer();
  await screen.loadPending(() => true);
  assert.equal(screen.pendingBox.hidden, true);
  assert.deepEqual(await readPending().then((found) => Object.keys(found)), ['result', 'gui']);
});

test("the Overview's review panel has ids of its own and keeps the keyboard when the card is read again", async (t) => {
  const dom = setup(t);
  const HASH = 'abcd1234'.padEnd(64, '0');
  const item = { result: { name: 'design/pay.prepared.json', path: '/work/app/design/pay.prepared.json', preparedAt: '2026-11-16T09:30:00Z',
    summary: '', proposalId: null, changeSetId: 'chg_pay', requestHash: HASH, hash8: 'abcd1234', lines: [], counts: {},
    operations: [], operationCount: 0, approval: { required: true, mode: 'strict', reasons: [], riskFlags: [] },
    impacts: [], impactCount: 0, warnings: [], warningCount: 0, lifecycleChanges: [],
    approvalFile: { path: '/work/app/design/pay.approval.json', state: 'absent', reusable: false },
    canAct: true, blockedBy: null, approver: 'Kim', command: APPROVE, cut: false }, gui: { snapshotHash: 'h1', generation: 1, edit: true } };
  const net = installFetch((url) => (url.startsWith('/api/pending/item') ? item : url === '/api/pending' ? answer() : { result: null }));
  t.after(net.remove);
  const screen = Object.create(OverviewScreen.prototype);
  Object.assign(screen, { pendingBox: dom.el('div'), toast: () => {}, openReview: () => {} });
  dom.document.body.append(screen.pendingBox);
  await screen.loadPending();
  await screen.pendingReview.open('design/pay.prepared.json');
  const title = () => screen.pendingBox.querySelector('#ov-pend-review-title');
  assert.equal(screen.pendingBox.querySelector('section.pend-review').getAttribute('aria-labelledby'), 'ov-pend-review-title');
  assert.equal(dom.document.activeElement, title());
  const before = title();
  await screen.loadPending();
  assert.notEqual(title(), before, 'the card was drawn anew');
  assert.equal(dom.document.activeElement, title(), 'the keyboard stays on the panel');
});

test("Home's slot: hidden while nothing waits, the card once a request waits, and a later read wins", async (t) => {
  setup(t);
  const answers = [answer({ items: [] }), answer()];
  let slot = new PendingSlot({ read: async () => answers.shift() });
  assert.equal(slot.element().hidden, true);
  await slot.read();
  assert.equal(slot.element().hidden, true, 'nothing waits: nothing is drawn');
  await slot.read();
  assert.equal(slot.element().hidden, false);
  assert.equal(slot.element().querySelectorAll('ul.pend-list > li').length, 2);
  let release;
  const slow = new Promise((resolve) => { release = resolve; });
  const replies = [slow, Promise.resolve(answer({ items: [] }))];
  slot = new PendingSlot({ read: () => replies.shift() });
  const first = slot.read();
  await slot.read();
  release(answer());
  await first;
  assert.equal(slot.element().hidden, true, 'the late answer of an earlier read is dropped');
});

test('stacked cards stand in order in one box and are read together', async (t) => {
  setup(t);
  const read = [];
  const card = (name) => ({ box: document.createElement('div'), element() { return this.box; }, read: async () => read.push(name) });
  const [a, b] = [card('a'), card('b')];
  const stack = stackCards(a, b);
  assert.deepEqual([...stack.element().children], [a.box, b.box]);
  await stack.read();
  assert.deepEqual(read, ['a', 'b']);
});
