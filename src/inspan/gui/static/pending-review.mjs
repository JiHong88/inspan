// The review panel of the pending-approval card (pending.mjs): one waiting prepared request in full
// (GET /api/pending/item, gui_approve) and the person's own decision on it. [Review] opens the panel under the
// request; it shows what the terminal would show, and, on a server that writes (`gui.edit`) and a request the GUI
// can act on (`canAct`), [Approve and apply] (approval required: the approver's name, prefilled with the server's
// git user.name) or [Apply], and [Reject] (an optional reason). Each asks once more in plain words (approve as
// <name>, apply ChangeSet <id>, request <hash8>) before one POST. The answer is shown at the top of the card
// (ChangeSet, approval file) and the owner reads the card and the model again; a refusal (409: the request
// changed, no longer waits, stays in the terminal, or an approval file is in the way) is said and the card is
// read again, and so is the open request (its new requestHash and approval file). A repair, or a server started
// with --read-only, keeps the line to copy and no button. While the question is open the name is not edited: the
// name the question says is the one recorded.
// Keyboard: the panel is a labelled region whose heading takes the keyboard when it opens; Esc answers an open
// question with [Cancel], else closes the panel and gives the keyboard back to its [Review] button. The owner's own
// drawings (a read of the card) go through keepFocus(), so the keyboard stays on the control it was on. Element ids
// carry `idPrefix`: Home and the Overview each have a panel, both in the page.
import { api } from './api.mjs';
import { append, cliButton, errorBox, h, localTime } from './dom.mjs';
import { LANG, S, errorMessage } from './i18n.mjs';

export const SHOWN_LINES = 30; // operation, impact and lifecycle rows drawn before "N more"
const SHEEN_MS = 1600; // the applied receipt's arrival shimmer: delay plus run (app.css holo-rim)
const SHEEN_DELAY_MS = 200;

export function readItem(name) {
  return api('/api/pending/item', { params: { path: name, lang: LANG } });
}

export function postDecision(action, body) {
  return api(`/api/pending/${action}`, { method: 'POST', body, retry: false });
}

// The words of a refusal: the code's own words where the panel has them, else the page's message for the code.
export function refusalWords(error, strings = S) {
  const R = strings.pending.panel.refused;
  const details = (error && error.details) || {};
  if (error.code === 'NOT_PENDING') return R.NOT_PENDING(strings.pending.reasons[details.reason] || details.reason || '');
  if (R[error.code]) return R[error.code];
  return errorMessage(error.code, error.message);
}

function list(items, total, row, more) {
  if (!items.length) return null;
  const shown = items.slice(0, SHOWN_LINES);
  const rest = Math.max(0, total - shown.length);
  return [h('ul', { class: 'pend-rlist' }, shown.map((item) => h('li', null, row(item)))),
    rest ? h('p', { class: 'note' }, more(rest)) : null];
}

// One warning line of the request; an IMPORTANT_CHANGE line (a value marked important, x-important) gets its label.
export function warningRow(line, strings = S) {
  const marked = /^(?:[^:\s]+: )?IMPORTANT_CHANGE: /.exec(line);
  if (!marked) return line;
  return [h('strong', null, strings.pending.panel.importantChange), ' ', line.slice(marked[0].length)];
}

export class PendingReview {
  // `redraw()` draws the card again (the owner's paint); `onDone(action, payload)` after a decision was recorded;
  // `onRefresh()` reads the card again after a refusal; `toast(text)` after a line was copied; `idPrefix` keeps
  // the panel's element ids apart from another owner's.
  constructor({ read = readItem, post = postDecision, redraw = () => {}, onDone = () => {}, onRefresh = () => {}, toast = () => {},
    idPrefix = '' } = {}) {
    Object.assign(this, { read, post, redraw, onDone, onRefresh, toast, prefix: idPrefix });
    this.name = null; // the request whose panel is open
    this.answer = null; // its /api/pending/item answer, or {error}
    this.approver = '';
    this.reason = '';
    this.armed = null; // 'apply' | 'reject': the question before the POST is open
    this.who = ''; // the name the open question says, and the one the POST records
    this.posting = null;
    this.notice = null; // what a refusal said: {code, words}
    this.done = null; // {action, result} of the last decision, shown at the top of the card
    this.built = new Map(); // the controls of the last drawing, to give the keyboard to
    this.turn = 0;
  }

  isOpen(name) {
    return this.name === name;
  }

  // Gives the keyboard to a control of the last drawing (data-act), after the owner drew it.
  focus(act) {
    const el = this.built.get(act);
    if (el && el.isConnected !== false) el.focus();
  }

  paint(focusOn) {
    this.built = new Map();
    this.redraw();
    if (focusOn) this.focus(focusOn);
  }

  // The control of the last drawing that has the keyboard (its data-act), or null.
  focused() {
    const active = globalThis.document ? globalThis.document.activeElement : null;
    if (!active) return null;
    for (const [key, el] of this.built) if (el === active) return key;
    return null;
  }

  // The owner's own drawing of the card (`draw()`, after a read): the keyboard goes back to the control it was on.
  keepFocus(draw) {
    const act = this.focused();
    draw();
    if (act) this.focus(act);
  }

  id(name) {
    return `${this.prefix}${name}`;
  }

  // [Review] of one request: opens its panel (another one closes), or closes it when it is the open one.
  async open(name) {
    if (this.posting) return;
    if (this.name === name) {
      this.close();
      return;
    }
    this.turn += 1;
    const turn = this.turn;
    Object.assign(this, { name, answer: null, armed: null, notice: null, approver: '', reason: '' });
    this.paint();
    let answer;
    try {
      answer = await this.read(name);
    } catch (error) {
      answer = { error };
    }
    if (turn !== this.turn || this.name !== name) return;
    this.answer = answer;
    this.approver = (answer.result && answer.result.approver) || '';
    this.paint('title');
  }

  close() {
    if (this.posting) return;
    const name = this.name;
    this.turn += 1;
    Object.assign(this, { name: null, answer: null, armed: null, notice: null });
    this.paint(name ? `review:${name}` : null);
  }

  arm(kind) {
    if (this.posting) return;
    const r = this.answer && this.answer.result;
    const named = kind === 'reject' || Boolean(r && r.approval.required && !r.approvalFile.reusable); // the name is recorded
    if (named && !this.approver.trim()) {
      this.notice = { code: 'NO_NAME', words: S.pending.panel.noName };
      this.paint('approver');
      return;
    }
    this.notice = null;
    this.armed = kind;
    this.who = this.approver.trim();
    this.paint(kind === 'reject' ? 'reason' : 'yes');
  }

  disarm() {
    if (this.posting) return;
    const was = this.armed;
    this.armed = null;
    this.paint(was);
  }

  dismiss() {
    this.done = null;
    this.paint();
  }

  // [Yes] of the open question: one POST. Success: the result at the top of the card and the owner reads again.
  async decide() {
    const kind = this.armed;
    const r = this.answer && this.answer.result;
    if (!kind || this.posting || !r) return;
    const body = { path: r.name, requestHash: r.requestHash };
    if (kind === 'apply' && r.approval.required && !r.approvalFile.reusable) body.approvedBy = this.who; // a new approval
    if (kind === 'reject') {
      body.rejectedBy = this.who;
      if (this.reason.trim()) body.reason = this.reason.trim();
    }
    this.posting = kind;
    this.paint('yes');
    let payload;
    try {
      payload = await this.post(kind, body);
    } catch (error) {
      this.posting = null;
      this.armed = null;
      this.notice = { code: error.code, words: refusalWords(error) };
      if (error.status === 409 || error.code === 'NOT_FOUND') this.onRefresh();
      this.paint('notice');
      // The request may be another one now (prepared again), or an approval may stand in its file (written before
      // the apply failed): what the panel shows is read again, and the refusal stays said.
      const details = error.details || {};
      if ((error.status === 409 && error.code !== 'NOT_PENDING') || details.approvalPath) await this.reread(r.name);
      return;
    }
    this.posting = null;
    this.turn += 1;
    Object.assign(this, { name: null, answer: null, armed: null, notice: null, done: { action: kind, result: payload.result, at: Date.now() } });
    this.paint('done');
    this.onDone(kind, payload);
  }

  // The open request read again after a refusal: the panel keeps its notice and the name typed.
  async reread(name) {
    const turn = this.turn;
    let answer;
    try {
      answer = await this.read(name);
    } catch (error) {
      answer = { error };
    }
    if (turn !== this.turn || this.name !== name || this.posting) return;
    this.answer = answer;
    if (!this.approver) this.approver = (answer.result && answer.result.approver) || '';
    this.paint('notice');
  }

  // Whether the card has something to say at its top even when nothing waits (top()).
  hasTop() {
    return Boolean(this.done || (this.name && this.notice));
  }

  // The box at the top of the card: the last decision, or what a refusal said of a request no longer listed.
  top(listed) {
    const R = S.pending.panel;
    if (this.name && this.notice && !listed.includes(this.name)) {
      const notice = this.notice;
      Object.assign(this, { name: null, answer: null, armed: null, notice: null });
      const box = h('div', { class: 'error pend-done', role: 'alert', tabindex: '-1' }, notice.words);
      this.built.set('notice', box);
      return box;
    }
    if (!this.done) return null;
    const { action, result } = this.done;
    const ok = action === 'reject' || result.status === 'applied';
    const lines = action === 'reject' ? [R.rejected(result.changeSetId), R.decisionAt(result.approvalPath)]
      : [ok ? R.applied(result.changeSetId) : R.notApplied(result.changeSetId, result.status),
        result.approvalPath ? (result.approvalReused ? R.reusedAt(result.approvalPath, result.approvedBy || '') : R.approvalAt(result.approvalPath)) : R.noApproval];
    const close = h('button', { type: 'button', class: 'ghost small', dataset: { act: 'done' }, onclick: () => this.dismiss() }, R.dismiss);
    this.built.set('done', close);
    // The arrival shimmer (app.css .pend-done.fresh) runs once: a redraw within it resumes it at the same point.
    const age = Date.now() - (this.done.at || 0);
    const fresh = age < SHEEN_MS;
    return h('div', { class: ['pend-done', ok ? null : 'error', fresh ? 'fresh' : null].filter(Boolean).join(' '), role: 'status', dataset: { action },
      style: fresh ? { '--sheen-at': `${SHEEN_DELAY_MS - age}ms` } : null },
      lines.map((line) => h('p', null, line)), result.error ? h('p', { class: 'note' }, result.error.message || result.error.code) : null, close);
  }

  // The [Review] button of one request; aria-expanded says whether its panel is open.
  button(entry) {
    const R = S.pending.panel;
    const open = this.isOpen(entry.name);
    const button = h('button', { type: 'button', class: 'small pend-open', 'aria-expanded': open ? 'true' : 'false',
      'aria-controls': open ? this.id('pend-review') : null, dataset: { act: `review:${entry.name}` }, title: R.openTitle,
      onclick: () => this.open(entry.name) }, open ? R.hide : R.open);
    this.built.set(`review:${entry.name}`, button);
    return button;
  }

  // The panel of the open request (null for any other).
  panel(entry) {
    if (!this.isOpen(entry.name)) return null;
    const R = S.pending.panel;
    const keys = (event) => {
      if (event.key !== 'Escape' || this.posting) return;
      event.preventDefault();
      event.stopPropagation();
      if (this.armed) this.disarm();
      else this.close();
    };
    const box = h('section', { class: 'pend-review', id: this.id('pend-review'), 'aria-labelledby': this.id('pend-review-title'), onkeydown: keys });
    const answer = this.answer;
    if (!answer) {
      box.append(h('div', { class: 'loading', role: 'status' }, R.loading));
      return box;
    }
    if (answer.error) {
      append(box, [this.notice ? this.noticeBox() : null, errorBox(answer.error), this.closeButton()]);
      return box;
    }
    const r = answer.result;
    const edit = answer.gui && answer.gui.edit === true;
    const title = h('h5', { id: this.id('pend-review-title'), tabindex: '-1' }, R.title(r.hash8));
    this.built.set('title', title);
    append(box, [title,
      r.summary ? h('p', { class: 'pend-rsummary' }, r.summary) : null,
      h('dl', { class: 'facts' },
        h('dt', null, 'ChangeSet'), h('dd', null, h('code', null, r.changeSetId)),
        h('dt', null, R.requestHash), h('dd', null, h('code', { class: 'path' }, r.requestHash)),
        h('dt', null, R.file), h('dd', null, h('code', { class: 'path' }, r.path)),
        h('dt', null, R.prepared), h('dd', null, localTime(r.preparedAt))),
      h('div', { class: 'pend-rpart' }, h('h6', null, r.approval.required ? R.required : R.notRequired),
        r.approval.required ? list(r.approval.reasons, r.approval.reasons.length, (line) => line, R.more) : null),
      h('div', { class: 'pend-rpart' }, h('h6', null, R.operations(r.operationCount)),
        list(r.operations, r.operationCount, (line) => line, R.more)),
      r.impactCount ? h('div', { class: 'pend-rpart' }, h('h6', null, R.impacts(r.impactCount)),
        list(r.impacts, r.impactCount, (item) => [item.name, ' — ', R.decisions[item.decision] || item.decision], R.more)) : null,
      r.lifecycleChanges.length ? h('div', { class: 'pend-rpart' }, h('h6', null, R.lifecycle),
        list(r.lifecycleChanges, r.lifecycleChanges.length, (item) => `${item.name}: ${item.from} → ${item.to}`, R.more)) : null,
      r.warningCount ? h('div', { class: 'pend-rpart' }, h('h6', null, R.warnings(r.warningCount)),
        list(r.warnings, r.warningCount, warningRow, R.more)) : null,
      r.cut ? h('p', { class: 'note' }, R.cut) : null,
      this.approvalNote(r),
      this.actions(r, edit),
      this.notice ? this.noticeBox() : null]);
    return box;
  }

  approvalNote(r) {
    const R = S.pending.panel;
    const file = r.approvalFile;
    if (file.state === 'absent') return null;
    if (!r.approval.required) return h('p', { class: 'note' }, file.state === 'approved' ? R.unused : R.occupied);
    if (file.reusable) return h('p', { class: 'note' }, R.existing(file.approvedBy || '', S.focus.approval.via[file.approvedVia] || file.approvedVia || ''));
    return null;
  }

  noticeBox() {
    const notice = h('div', { class: 'error pend-rnotice', role: 'alert', tabindex: '-1' }, this.notice.words);
    this.built.set('notice', notice);
    return notice;
  }

  closeButton() {
    const button = h('button', { type: 'button', class: 'ghost small', dataset: { act: 'close' }, onclick: () => this.close() }, S.pending.panel.close);
    this.built.set('close', button);
    return button;
  }

  // What the person can do: the buttons and the question, or why there is none and the line to copy.
  actions(r, edit) {
    const R = S.pending.panel;
    const terminal = h('div', { class: 'pend-run' }, cliButton(r.command, this.toast));
    if (!r.canAct) return h('div', { class: 'pend-ractions' }, h('p', { class: 'note' }, R.blocked[r.blockedBy] || r.blockedBy), terminal, this.closeButton());
    if (!edit) return h('div', { class: 'pend-ractions' }, h('p', { class: 'note' }, R.readOnly), terminal, this.closeButton());
    const busy = Boolean(this.posting);
    const control = (act, label, action, extra = {}) => {
      const button = h('button', { type: 'button', class: `small pend-${act}`, dataset: { act }, onclick: () => (this.posting ? undefined : action()),
        ...(busy ? { 'aria-disabled': 'true' } : {}), ...extra }, label);
      this.built.set(act, button);
      return button;
    };
    const required = r.approval.required && !r.approvalFile.reusable;
    // While the question is open the name is shown as it is asked and is not edited (readonly).
    const name = this.field('approver', R.approver, this.armed ? this.who : this.approver, (value) => { this.approver = value; }, Boolean(this.armed));
    const reason = this.armed === 'reject' ? this.field('reason', R.reason, this.reason, (value) => { this.reason = value; }) : null;
    if (this.armed) {
      const who = this.who;
      const ask = this.armed === 'reject' ? R.askReject(who, r.hash8)
        : required ? R.askApprove(who, r.changeSetId, r.hash8) : R.askApply(r.changeSetId, r.hash8);
      return h('div', { class: 'pend-ractions', dataset: { armed: this.armed } }, name, reason,
        h('p', { class: 'pend-ask', id: this.id('pend-ask') }, ask),
        control('yes', this.posting ? (this.armed === 'reject' ? R.rejecting : R.applying) : (this.armed === 'reject' ? R.rejectYes : R.yes),
          () => this.decide(), { 'aria-describedby': this.id('pend-ask'), ...(this.posting ? { 'aria-busy': 'true' } : {}) }),
        control('no', R.no, () => this.disarm()));
    }
    return h('div', { class: 'pend-ractions' }, name,
      control('apply', r.approval.required ? R.approveApply : R.apply, () => this.arm('apply')),
      r.canReject === false ? null : control('reject', R.reject, () => this.arm('reject')),
      this.closeButton(),
      h('details', { class: 'pend-rterminal' }, h('summary', null, R.terminal), terminal));
  }

  // A labelled one-line input whose value is kept as it is typed (no drawing: the keyboard stays in it); a
  // `fixed` one is readonly and keeps nothing.
  field(act, label, value, keep, fixed = false) {
    const id = this.id(`pend-${act}`);
    const input = h('input', { type: 'text', id, value, maxlength: act === 'reason' ? '1000' : '200', autocomplete: act === 'approver' ? 'name' : 'off',
      readonly: fixed, dataset: { act }, oninput: (event) => (fixed ? undefined : keep(event.target.value)) });
    input.value = value;
    this.built.set(act, input);
    return h('label', { class: 'pend-field', for: id }, h('span', null, label), input);
  }
}
