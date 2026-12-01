// The pending-approval card at the top of the Overview: prepared requests in the project's design folder that wait
// for a person (GET /api/pending, gui_pending). Each request carries the one line the person copies into their own
// terminal, where `inspan apply … --approve` shows what is approved and asks the name and `yes <hash8>`, and, with a
// review controller (pending-review.mjs), [Review]: its panel shows the request in full and lets the person approve
// and apply, apply, or reject it here. The card is drawn while a request or an open review batch waits, while the
// server could read only part of the design folder (`cut`: a request may wait in the rest), or while the last
// decision taken here is shown, and nothing is drawn otherwise. Below the requests, the deferred-review section
// (`deferred` of the answer, gui_deferred): changes applied under approval.deferReview that wait for the person,
// each with why, [Accept] and [Roll back] (prepares the rollback into design/, where it then waits above).
import { api } from './api.mjs';
import { card, clear, cliButton, errorBox, h, localTime } from './dom.mjs';
import { S } from './i18n.mjs';
import { PendingReview } from './pending-review.mjs';

// The operation counts of a request in words ("add Node 2 · add relation 3"); a kind without words keeps its name.
export function countWords(counts) {
  return Object.entries(counts || {}).map(([kind, n]) => S.pending.count(S.pending.kinds[kind] || kind, n)).join(' · ');
}

// /api/pending as {result, gui}, or {error} when it failed (the card then says so).
export async function readPending() {
  try {
    return await api('/api/pending');
  } catch (error) {
    return { error };
  }
}

// Whether the answer has anything to draw: a request, an open review batch, a folder read only in part, or an error.
// Stale or changed files alone draw nothing: superseded requests stay in the folder for good.
export function hasPending(answer) {
  if (!answer) return false;
  if (answer.error) return true;
  const r = answer.result || {};
  return Boolean(r.total) || Boolean(r.reviewOpen) || Boolean(r.cut) || Boolean(r.deferred && r.deferred.total);
}

// The person's review of a deferred change: POST /api/deferred/accept or /api/deferred/rollback (gui_deferred).
export function postDeferred(kind, body) {
  return api(`/api/deferred/${kind}`, { method: 'POST', body });
}

// The deferred-review section: the open changes applied before a person saw them, oldest first, or null when there
// are none. With `edit` (a server without --read-only) each row has [Accept], [Accept all up to here] (the oldest
// ones down to it) and [Roll back], which needs a reason and is switched off while later changes block it.
// `onDone(kind, payload)` runs after a recorded decision (the card is read again).
export function deferredSection(block, { edit = false, post = postDeferred, onDone = () => {} } = {}) {
  if (!block || !block.total) return null;
  const D = S.pending.deferred;
  const items = block.items || [];
  const reason = edit ? h('input', { type: 'text', class: 'pend-reason', maxlength: 1000, 'aria-label': D.reason }) : null;
  const status = h('div', { class: 'pend-status', role: 'status' });
  const act = async (kind, body, said) => {
    try {
      const payload = await post(kind, body);
      clear(status, h('p', { class: 'note' }, said(payload.result || {})));
      onDone(kind, payload);
    } catch (error) {
      clear(status, errorBox(error));
    }
  };
  const words = () => {
    const text = reason ? String(reason.value || '').trim() : '';
    return text ? { reason: text } : {};
  };
  const row = (entry, index) => {
    const rollback = entry.rollback || {};
    const buttons = edit ? h('div', { class: 'pend-run' },
      h('button', { type: 'button', class: 'small', title: D.acceptTitle, dataset: { act: 'accept' },
        onclick: () => act('accept', { changeSetIds: [entry.changeSetId], ...words() }, (r) => D.accepted((r.records || []).length)) }, D.accept),
      index ? h('button', { type: 'button', class: 'small', title: D.acceptUpToTitle(index + 1), dataset: { act: 'accept-up-to' },
        onclick: () => act('accept', { changeSetIds: items.slice(0, index + 1).map((item) => item.changeSetId), ...words() },
          (r) => D.accepted((r.records || []).length)) }, D.acceptUpTo) : null,
      h('button', { type: 'button', class: 'small', title: D.rollbackTitle, dataset: { act: 'rollback' }, disabled: rollback.state !== 'available',
        onclick: () => {
          const why = words().reason;
          if (!why) {
            clear(status, h('p', { class: 'note' }, D.needReason));
            return undefined;
          }
          return act('rollback', { changeSetId: entry.changeSetId, reason: why }, (r) => D.prepared(r.name || ''));
        } }, D.rollback)) : null;
    const blocked = rollback.state === 'blocked' ? D.blocked(rollback.blockedBy || [])
      : rollback.state === 'unavailable' ? D.unavailable(rollback.reason || '') : null;
    return h('li', { dataset: { changeSet: entry.changeSetId } },
      h('div', { class: 'pend-head' }, h('b', null, entry.summary || entry.changeSetId),
        h('span', { class: 'note' }, `${localTime(entry.appliedAt)} · ${entry.changeSetId}`)),
      h('p', { class: 'pend-what' }, [countWords(entry.counts), D.what(entry.operationCount || 0, entry.impactCount || 0)].filter(Boolean).join(' · ')),
      (entry.reasons || []).length ? h('div', { class: 'pend-why' }, h('span', { class: 'note' }, D.why),
        h('ul', null, entry.reasons.map((text) => h('li', null, text)))) : null,
      blocked ? h('p', { class: 'note' }, blocked) : null,
      buttons);
  };
  return h('div', { class: 'pend-deferred', dataset: { section: 'deferred' } },
    h('h5', null, D.title(block.open, block.maxOpen)),
    block.enabled === false ? h('p', { class: 'note' }, D.off) : null,
    h('ul', { class: 'pend-list' }, items.map(row)),
    block.total > items.length ? h('p', { class: 'note' }, D.more(block.total - items.length)) : null,
    edit ? h('label', { class: 'pend-reason-label' }, D.reason, reason) : h('p', { class: 'note' }, D.readOnly),
    h('p', { class: 'note' }, D.code),
    status);
}

function item(entry, toast, review) {
  const L = S.pending;
  const what = [countWords(entry.counts), entry.approvalRequired ? L.required : L.notRequired,
    entry.impactCount ? L.impacts(entry.impactCount) : null].filter(Boolean).join(' · ');
  return h('li', { dataset: { path: entry.path } },
    h('div', { class: 'pend-head' }, h('b', null, entry.summary || entry.name),
      h('span', { class: 'note', title: entry.path }, `${localTime(entry.preparedAt)} · ${entry.name}`)),
    h('p', { class: 'pend-what' }, what),
    h('div', { class: 'pend-run' }, review ? review.button(entry) : null, cliButton(entry.command, toast),
      h('span', { class: 'note' }, entry.approvalRequired ? L.runApprove(entry.hash8) : L.runApply)),
    review ? review.panel(entry) : null);
}

// The card, or null when nothing waits. `openReview()` opens the Review tab's list of batches; `review` (a
// PendingReview) adds [Review] and its panel to each request, and the last decision at the top.
export function pendingCard(answer, { toast, openReview = () => {}, review = null, postDeferred: post = postDeferred } = {}) {
  const shown = review && review.hasTop();
  if (!hasPending(answer) && !shown) return null;
  const L = S.pending;
  if (answer && answer.error) return card({ title: L.title }, errorBox(answer.error));
  const r = (answer && answer.result) || { items: [], total: 0 };
  const items = r.items || [];
  const skipped = r.skipped || [];
  const notApplied = Object.entries(r.skippedCounts || {}).filter(([reason]) => reason !== 'applied').reduce((n, [, count]) => n + count, 0);
  const edit = Boolean(answer && answer.gui && answer.gui.edit);
  const deferred = deferredSection(r.deferred, { edit, post, onDone: () => (review ? review.onRefresh() : undefined) });
  return card({ title: L.title, sub: !r.total && r.cut ? L.noneChecked : !r.total && deferred ? null : L.sub(r.total || 0) },
    review ? review.top(items.map((entry) => entry.name)) : null,
    items.length ? h('ul', { class: 'pend-list' }, items.map((entry) => item(entry, toast, review))) : null,
    r.total > items.length ? h('p', { class: 'note' }, L.more(r.total - items.length)) : null,
    r.reviewOpen ? h('p', null, h('button', { type: 'button', class: 'link', onclick: () => openReview() }, L.review(r.reviewOpen))) : null,
    notApplied ? h('details', { class: 'pend-skipped' }, h('summary', null, L.skipped(notApplied)),
      h('ul', null, skipped.map((s) => h('li', null, h('code', null, s.path), ` — ${L.reasons[s.reason] || s.reason}`)))) : null,
    r.cut ? h('p', { class: 'note' }, L.cut) : null,
    deferred);
}

// The review controller of a card's owner: its panel draws through `paint()`, a refusal reads the card again, and a
// decision reads the card again and, after an apply, tells the page the model changed (`onApplied(snapshotHash)`).
// `idPrefix` keeps the ids of this owner's panel apart from the other owner's (Home and the Overview).
export function pendingReview(owner, { onApplied = () => {}, read, post, idPrefix = '' } = {}) {
  return new PendingReview({ read, post, idPrefix, toast: owner.toast, redraw: () => owner.paintPending(),
    onRefresh: () => owner.loadPending(),
    onDone: (action, payload) => {
      owner.loadPending();
      if (action === 'apply') onApplied(payload.gui && payload.gui.snapshotHash);
    } });
}

// The same card on Home (the Connections tab's start, where a server without a ledger lands): an element() and
// read() pair like open-items.mjs OpenItemsCard. The box stays hidden while nothing waits; a later read wins.
export class PendingSlot {
  constructor({ read = readPending, toast = () => {}, openReview = () => {}, onApplied = () => {}, review = {} } = {}) {
    Object.assign(this, { reader: read, toast, openReview });
    this.box = h('div', { class: 'hm-pending', dataset: { card: 'pending' }, hidden: true });
    this.asking = null;
    this.answer = null;
    this.review = pendingReview(this, { onApplied, idPrefix: 'hm-', ...review });
  }

  element() {
    return this.box;
  }

  async read() {
    const token = {};
    this.asking = token;
    const answer = await this.reader();
    if (this.asking !== token) return;
    this.answer = answer;
    this.paintPending();
  }

  loadPending() {
    return this.read();
  }

  // Drawn again after each read: the keyboard stays on the control of the card it was on (keepFocus).
  paintPending() {
    this.review.keepFocus(() => {
      const found = pendingCard(this.answer, { toast: this.toast, openReview: this.openReview, review: this.review });
      clear(this.box, found);
      this.box.hidden = !found;
    });
  }
}

// Several element()/read() cards as one (Home draws one card slot): drawn in order, read together.
export function stackCards(...cards) {
  const box = h('div', { class: 'hm-cards' }, cards.map((c) => c.element()));
  return { cards, element: () => box, read: () => Promise.all(cards.map((c) => c.read())) };
}
