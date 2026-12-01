// The batches of the Review tab's screen (review.mjs ReviewScreen): the list of batches
// (GET /api/review/sessions) and the card of one batch (GET /api/review/sessions/{id}), drawn by
// review-batch.mjs. Methods of the screen: review.mjs puts them on its prototype.
import { latest } from './api.mjs';
import { clear, errorBox, h } from './dom.mjs';
import { S } from './i18n.mjs';
import { HOLDING_STATES, SESSION_PAGE, copyOrSelect, sessionCard, sessionItem } from './review-batch.mjs';
import { adrift } from './review-rules.mjs';

export class ReviewSessions {
  // --- the batches ----------------------------------------------------------------------------------------
  sessionsKey() {
    return `${this.readingKey()}:${this.sessionsOffset}`;
  }

  // The list of batches, above the Edges they hold: one page, in the server's order (the batches that
  // hold Edges first, the newest first in each part). Read once per reading, per change of the work
  // folder and per move of the viewer to the list (readingKey), while it is on screen; a list read again
  // keeps its lines until the answer is here, and an answer that is not the one wanted any more is dropped.
  readSessions() {
    if (this.sessionsBox.hidden) return;
    const key = this.sessionsKey();
    if ((this.sessions && this.sessions.key === key) || this.sessionsAsking === key) return;
    if (this.sessionsError && this.sessionsError.key === key) return; // it failed: [Try again] or the page's recovery asks again
    this.sessionsAsking = key;
    this.sessionsError = null;
    this.sessionsBox.setAttribute('aria-busy', 'true');
    if (!this.sessions) clear(this.sessionsBox, this.sessionsHead(null), this.loading()); // a list read again keeps its lines until the answer is here
    const wanted = () => key === this.sessionsKey() && this.isOpen() && !this.sessionsBox.hidden;
    this.request('/api/review/sessions', { params: { limit: SESSION_PAGE, offset: this.sessionsOffset }, signal: latest('review-sessions') }).then((payload) => {
      if (this.sessionsAsking === key) this.sessionsAsking = null;
      if (!wanted()) return;
      this.sessions = { key, result: payload.result };
      this.sessionsBox.setAttribute('aria-busy', 'false');
      this.drawSessions();
    }, (error) => {
      if (this.sessionsAsking === key) this.sessionsAsking = null;
      if (error.code === 'ABORTED' || !wanted()) return;
      this.sessions = null;
      this.sessionsError = { key, error };
      this.sessionsBox.setAttribute('aria-busy', 'false');
      const retry = this.retryButton(() => {
        this.handOn(retry, this.sessionsBox);
        this.sessionsError = null;
        this.readSessions();
      });
      clear(this.sessionsBox, this.sessionsHead(null), errorBox(error), retry);
      this.onFailure(error);
    });
  }

  sessionsHead(result) {
    const B = S.review.batch;
    const states = result ? Object.entries(result.states).filter(([, count]) => count).map(([state, count]) => `${B.states[state] || state} ${count}`) : [];
    return h('div', { class: 'rv-sesshead' }, h('h4', null, B.list, result ? [' ', h('span', { class: 'sub' }, String(result.total))] : null),
      states.length ? h('span', { class: 'sub rv-sessstates' }, states.join(' · ')) : null);
  }

  drawSessions() {
    const B = S.review.batch;
    const { result } = this.sessions;
    const { items, total, offset } = result;
    const held = this.sessionsBox.contains(document.activeElement);
    const pager = total > items.length || offset > 0 ? h('div', { class: 'rv-sesspager' },
      h('button', { type: 'button', class: 'small rv-sessnewer', disabled: offset <= 0, onclick: () => this.turnSessions(-1) }, B.newer),
      h('span', { class: 'sub', role: 'status' }, items.length ? B.range(offset + 1, offset + items.length, total) : ''),
      h('button', { type: 'button', class: 'small rv-sessolder', disabled: offset + items.length >= total, onclick: () => this.turnSessions(1) }, B.older)) : null;
    clear(this.sessionsBox, this.sessionsHead(result),
      items.length ? h('ul', { class: 'rv-sesslist' }, items.map((item) => sessionItem(item, { onOpen: (id) => this.pick({ kind: 'batch', id }) })))
        : h('p', { class: 'note pad rv-sessnone' }, B.none, ' ', B.kept(result.workDir)),
      pager,
      result.ignored ? h('p', { class: 'note pad rv-ignored' }, B.ignored(result.ignored)) : null);
    const first = this.sessionsBox.querySelector('button.rv-session');
    if (first) first.setAttribute('tabindex', '0'); // one stop for Tab; the arrow keys walk the batches
    // The list was drawn anew under the keyboard, or the box was given it while the list was read
    // (showCenter): it goes to the batch whose card was open last, else to the first.
    if (held && (adrift() || document.activeElement === this.sessionsBox)) this.focusBatch();
    // A batch the list shows as closed holds nothing: a drafted decision the tray had set aside for it is free at once.
    if (this.freeHeld(new Set(items.filter((item) => !HOLDING_STATES.includes(item.state)).map((item) => item.id)))) {
      for (const drawn of this.rows.values()) drawn.update();
      this.drawTray();
    }
    this.learnBatches(items.map((item) => item.id), { quiet: offset > 0 }); // a later page holds older batches: turning to it is no news
  }

  // The batches this window has seen. A list that names one it had not seen, after its first list of
  // them, shows that another window or a terminal changed the work folder: the numbers are read again.
  // `quiet`: the batch is this window's own work, whose numbers are read anyway.
  learnBatches(ids, { quiet = false } = {}) {
    const first = this.batches === null;
    if (first) this.batches = new Set();
    const fresh = ids.filter((id) => !this.batches.has(id));
    for (const id of fresh) this.batches.add(id);
    if (fresh.length && !first && !quiet) this.refreshSummary();
  }

  turnSessions(step) {
    const offset = Math.max(0, this.sessionsOffset + step * SESSION_PAGE);
    if (offset === this.sessionsOffset || this.sessionsAsking !== null) return;
    this.sessionsOffset = offset;
    this.readSessions();
  }

  // ↑/↓, Home and End walk the batches; Enter or Space opens the card of the one in focus.
  sessionKeys(event) {
    const stops = [...this.sessionsBox.querySelectorAll('button.rv-session')];
    const index = stops.indexOf(event.target.closest ? event.target.closest('button.rv-session') : null);
    const move = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: stops.length - 1 }[event.key];
    if (move === undefined || index < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const next = stops[Math.max(0, Math.min(stops.length - 1, move))];
    for (const stop of stops) stop.setAttribute('tabindex', stop === next ? '0' : '-1');
    next.focus();
  }

  // --- the card of one batch ------------------------------------------------------------------------------
  cardKey() {
    return this.scope.kind === 'batch' ? `${this.generation}:${this.scope.id}` : null;
  }

  // The card of the batch the address names. Its state is computed by the server on every read, so it
  // is read again with the model ("model changed") and after a change of the work folder. A batch
  // the work folder does not have gives way to the list of batches.
  readCard() {
    const key = this.cardKey();
    const id = this.scope.id;
    this.page = null;
    if (this.rows.size) this.dropRows();
    this.pagerWaits(null);
    if (this.shownCard && this.shownCard.key === key) {
      this.firstListHere();
      return;
    }
    if (this.cardAsking === key) return;
    if (this.cardError && this.cardError.key === key) return; // it failed: [Try again] or the page's recovery asks again
    this.cardAsking = key;
    this.cardError = null;
    this.cardBox.setAttribute('aria-busy', 'true');
    // The same batch read again keeps its card until the answer is here; another batch starts empty.
    if (!this.shownCard || this.shownCard.id !== id) {
      this.shownCard = null;
      clear(this.cardBox, this.loading());
    }
    this.request(`/api/review/sessions/${encodeURIComponent(id)}`, { signal: latest('review-card') }).then((payload) => {
      this.firstListHere();
      if (this.cardAsking === key) this.cardAsking = null;
      if (key !== this.cardKey() || !this.isOpen()) return;
      this.shownCard = { key, id, payload };
      this.noteCard(payload.result);
      this.cardBox.setAttribute('aria-busy', 'false');
      this.drawCard();
      this.drawTray(); // what the card says of its Edges shows in the tray at once: held by it, or free again
      this.verifyDrafts();
    }, (error) => {
      if (error.code !== 'ABORTED') this.firstListHere();
      if (this.cardAsking === key) this.cardAsking = null;
      if (error.code === 'ABORTED' || key !== this.cardKey() || !this.isOpen()) return;
      if (error.code === 'NOT_FOUND') { // the work folder has no such batch
        this.scope = { kind: 'view', view: 'batched' };
        this.normalise('batch');
        this.markLanes();
        this.sync();
        return;
      }
      this.cardError = { key, error };
      this.shownCard = null;
      this.cardBox.setAttribute('aria-busy', 'false');
      const retry = this.retryButton(() => {
        this.handOn(retry, this.cardBox);
        this.cardError = null;
        this.readList();
      });
      clear(this.cardBox, errorBox(error), retry);
      this.onFailure(error);
    });
  }

  // What a card that was just read says of its Edges: a batch that is open or needs re-prepare holds
  // each of them, with its decision; a closed one holds none.
  noteCard(card) {
    if (!HOLDING_STATES.includes(card.state)) this.freeHeld(new Set([card.id])); // the Edges it held itself, not those another batch holds now
    else for (const row of card.decisions) this.heldBy.set(row.edgeId, { id: card.id, state: card.state, decision: row.decision });
    this.learnBatches([card.id], { quiet: true });
  }

  // The card is drawn anew for every change of what it shows. The keyboard that stood on one of its
  // buttons goes to the button that took its place, or to the card itself when that button is gone;
  // never to the page body.
  drawCard() {
    if (!this.shownCard) return;
    const card = this.shownCard.payload.result;
    const held = this.cardBox.contains(document.activeElement);
    const stood = held ? ['rv-again', 'rv-abandon', 'rv-abandonyes', 'rv-abandonno', 'rv-cardback'].find((name) => document.activeElement.classList.contains(name)) : null;
    clear(this.cardBox, sessionCard(card, { edit: this.edit, posting: this.posting, armed: this.armed,
      notice: this.cardNotice ? [...this.refusalHead(this.cardNotice), this.refusalSaid(this.cardNotice)] : null,
      changed: this.cardChanged.get(card.id) || null,
      onCopy: (box, text, said) => this.copyCommand(box, text, said), onAgain: () => this.prepareAgain(), onAbandon: () => this.abandonBatch(),
      onArm: (on) => this.arm(on), onOpen: (id) => this.pick({ kind: 'batch', id }), onBack: () => this.pick({ kind: 'view', view: 'batched' }) }));
    if (held && adrift()) ((stood && this.cardBox.querySelector(`button.${stood}`)) || this.cardBox).focus();
  }

  // [Abandon] asks first; the keyboard goes to "keep" (the answer that changes nothing), and back to
  // [Abandon] when that is the answer (a press on "keep", or Esc on the question).
  arm(on) {
    this.armed = on;
    this.cardNotice = null;
    this.drawCard();
    const next = this.cardBox.querySelector(on ? '.rv-abandonno' : '.rv-abandon');
    if (next) next.focus();
  }

  // A press on a command's [Copy]: the clipboard when the browser gives it for a press, else the line
  // is selected so that the copy key takes it. The line says which of the two happened.
  async copyCommand(box, text, said) {
    const done = await copyOrSelect(box, text, this.copier);
    said.textContent = done === 'copied' ? S.copied : done === 'selected' ? S.review.batch.selected : S.review.batch.copyFailed;
    if (done === 'copied') this.toast(S.copied);
  }
}
