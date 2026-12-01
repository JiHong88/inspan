// The requests of the Review tab's screen that write (review.mjs ReviewScreen): [Prepare batch], [Save
// defers], [Abandon], [Prepare again] and [Defer the whole lane], one at a time, each read again from the
// work folder when no answer came. Methods of the screen: review.mjs puts them on its prototype.
import { S, errorMessage } from './i18n.mjs';
import { SESSION_PAGE, changedAfter, deferChunks, defersBody, defersState, draftParts, holdsSent, lostAnswer, lostCandidates, lostDefers, prepareBody, prepareState,
  refusalFacts, refusalOf, refusalWords, restoreParts } from './review-batch.mjs';
import { CHECK_AT_ONCE, CHECK_DEFERS, EXPECTS, LOST_PAGES, PAGE, adrift, draftSettle, laneParts, listOf, namesOf, toggles } from './review-rules.mjs';

export class ReviewWrites {
  // --- the requests that write ----------------------------------------------------------------------------
  // The one press of the tab that writes: nothing else is sent while its request is on its way, and the
  // page never sends a request a second time by itself (api.mjs retries reads only). `sent`: the draft
  // entries the press sends, as they were when it was made. Until end() their decisions and their notes
  // cannot be changed in this window (decide, noteTyped, dropEntry, deferLane), and their rows say so.
  begin(kind, sent = []) {
    this.posting = kind;
    this.sending = new Map(sent.map((entry) => [entry.edgeId, entry]));
    this.checking = false;
    this.redraw();
  }

  // One request that writes: {payload} or {error}.
  async post(path, body) {
    try {
      return { payload: await this.request(path, { method: 'POST', body }) };
    } catch (error) {
      return { error };
    }
  }

  // The press is over, whatever came of it: nothing is locked any more, and the page is told (onWrite).
  end() {
    this.posting = null;
    this.sending = new Map();
    this.checking = false;
    this.onWrite();
  }

  // Everything that shows a decision or a refusal, drawn again.
  redraw() {
    for (const drawn of this.rows.values()) drawn.update();
    if (this.shown) this.shown.update();
    this.drawTray();
    this.drawCard();
  }

  // [Prepare batch]: the draft's confirms, rejects and reopens that still stand, each with the revision
  // the viewer saw and its note; never a defer. On success the Edges of that batch leave the draft (the
  // other decisions stay), the work folder's lists are read again and the batch's card is shown. A
  // decision of the batch that another window changed while the request was on its way leaves the draft
  // too (the batch holds its Edge now), and the card says which those are. A refusal leaves the draft as
  // it is and says why, on the rows and in the tray. When no answer comes the work folder is read again
  // before anything is said (findPrepared).
  async prepareBatch() {
    const parts = draftParts(this.draft, this.stands);
    if (this.posting || prepareState({ edit: this.edit, summary: this.summary, parts, posting: null }).off) return;
    const key = this.draftFor;
    const replaces = this.replaces;
    const supersedes = replaces ? replaces.id : null;
    const sent = parts.batch.map((entry) => ({ ...entry }));
    const edgeIds = sent.map((entry) => entry.edgeId);
    this.refused = null;
    this.begin('prepare', sent);
    let { payload, error } = await this.post('/api/review/sessions', prepareBody(sent, supersedes));
    let found = false;
    let other = null; // a batch that holds what was sent with other notes: not the one this press asked for
    if (error && lostAnswer(error) && key === this.draftFor) {
      this.checking = true;
      this.drawTray();
      const seen = await this.findPrepared(sent, supersedes);
      found = Boolean(seen.card);
      payload = seen.card || null;
      error = found ? null : { code: seen.failed ? 'UNREACHABLE' : 'LOST', message: '' };
      other = seen.other || null;
    }
    this.end();
    if (key !== this.draftFor) { // the page shows another project now: its draft is not the one that was sent
      if (payload && key) draftSettle(this.storage, key, edgeIds, { replaced: Boolean(replaces) });
      this.redraw();
      return;
    }
    if (error) {
      this.refuse('prepare', error, edgeIds, other ? { other } : {});
      return;
    }
    const { id, hash8 } = payload.result;
    const changed = changedAfter(sent, this.draft);
    for (const edgeId of edgeIds) {
      this.draft.delete(edgeId);
      this.notes.delete(edgeId);
    }
    if (changed.length) this.cardChanged.set(id, changed);
    if (replaces && this.replaces && this.replaces.id === replaces.id) this.dropReplaces();
    this.keep();
    this.toast(found ? S.review.refused.lost.prepared(hash8) : S.review.prepared(hash8), 'info');
    const sender = document.activeElement === this.prepare;
    if (!this.isOpen()) { // the viewer left the tab: its address and its centre are not touched from here
      if (!found) this.refreshWork(); // (a batch that was found was found by reading the work folder again)
      this.redraw();
      return;
    }
    if (!found) {
      this.generation += 1; // the work folder changed: no list of before is shown again
      this.summaryError = null;
      this.heldBy.clear();
    }
    this.shownCard = { key: `${this.generation}:${id}`, id, payload };
    this.noteCard(payload.result);
    // The card is what the press led to. The keyboard that stood in the list goes to it when the list is
    // hidden (showCenter), and the one on the button that sent goes there now: the button is about to be
    // switched off with the draft empty.
    this.setScope({ kind: 'batch', id }, { push: true });
    this.setPane('list');
    if (sender || adrift()) this.cardBox.focus();
    this.redraw();
  }

  // No answer came to a [Prepare batch]. The request may have been carried out, so the work folder is
  // read again before the page says anything: the numbers and the list on screen (as after any change of
  // the folder), the first page of the batches, and the card of each batch there that could be the one
  // (open, replacing what was to be replaced, with the counts that were sent; LOST_SESSIONS at most).
  // {card}: the answer of the batch that holds exactly what was sent, notes included; {failed}: the server
  // could not be read; {other: {id, hash8}}: a batch holds the same decisions with other notes (somebody
  // else prepared it: the draft stays, and the tray says so); {}: no such batch is there.
  async findPrepared(sent, supersedes) {
    this.refreshWork();
    try {
      const list = await this.request('/api/review/sessions', { params: { limit: SESSION_PAGE, offset: 0 } });
      let other = null;
      for (const item of lostCandidates(list.result.items, sent, supersedes)) {
        const card = await this.request(`/api/review/sessions/${encodeURIComponent(item.id)}`);
        if (holdsSent(card.result, sent)) return { card };
        if (!other && holdsSent(card.result, sent, { notes: false })) other = { id: card.result.id, hash8: card.result.hash8 };
      }
      return other ? { other } : {};
    } catch {
      return { failed: true };
    }
  }

  // What a refused [Prepare batch] or [Save defers] tells: the reasons go on the rows and into the
  // tray; an Edge the server said is gone, changed or in another status is judged as if the page had
  // read it (out of the queue, or "check again"); one it could not tell about is read again; one a
  // batch holds is not sent again (it is listed with that batch). `sent`: the Edge ids of the request,
  // in the order they were sent; `more`: what the screen adds to the refusal (how many items the
  // requests before it recorded, a sentence of its own).
  refuse(kind, error, sent = [], more = {}) {
    const sender = document.activeElement === this.prepare || document.activeElement === this.saveDefers;
    const refused = { ...refusalOf(kind, error, sent), ...more };
    this.refused = refused;
    const facts = refusalFacts(refused);
    for (const edgeId of facts.absent) {
      if (!this.draft.has(edgeId)) continue;
      this.known.delete(edgeId);
      this.absent.add(edgeId);
      this.recheck(edgeId, { quiet: true });
    }
    for (const [edgeId, said] of facts.seen) {
      const entry = this.draft.get(edgeId);
      if (!entry || facts.absent.has(edgeId)) continue;
      const before = this.known.get(edgeId);
      this.known.set(edgeId, { revision: said.revision ?? (before ? before.revision : entry.revision), status: said.status ?? (before ? before.status : EXPECTS[entry.decision]) });
      this.recheck(edgeId, { quiet: true });
    }
    for (const edgeId of facts.unknown) {
      this.known.delete(edgeId);
      this.checks.delete(edgeId);
      this.unchecked.delete(edgeId);
    }
    // The batch that was to be replaced is closed or gone: the decisions stay, and replace nothing.
    const closed = kind === 'prepare' && Boolean(this.replaces) && (refused.code === 'SESSION_CLOSED' || refused.code === 'NOT_FOUND');
    if (closed) {
      this.dropReplaces();
      this.keep();
      this.refreshWork(); // the batches are not what the page last read
    }
    for (const [edgeId, holder] of facts.held) this.heldBy.set(edgeId, holder);
    // A batch this window did not know, or a server busy with another request of this GUI: something
    // else changed the work folder, and the numbers are read again.
    const known = this.batches || new Set();
    const fresh = [...facts.sessions].some((id) => !known.has(id));
    this.learnBatches([...facts.sessions], { quiet: true });
    if ((fresh || refused.code === 'GUI_BUSY') && !closed) this.refreshSummary();
    this.redraw();
    // Edges the server could not tell about are read again, and so are the decisions of this request
    // that a reading of the model passed over while they were on their way (dueChecks).
    if (this.isOpen() && (facts.unknown.size || this.listShown())) this.verifyDrafts();
    // A refused note: the keyboard goes to the row of its decision when the page shows it; the tray names
    // the Edge with a link otherwise. Not while the note field has the keyboard: somebody who is typing
    // there keeps it (letters typed on a row's button would decide that row), and the field is not given
    // to another Edge under them; the row and the tray say what was refused.
    const typing = document.activeElement === this.noteField;
    if (refused.noteOf && this.rows.has(refused.noteOf) && !typing) this.select(refused.noteOf, { focus: true });
    else if (sender || adrift()) this.refusedBox.focus();
  }

  // [Save defers]: every defer and undefer of the draft that still stands. Until it is pressed they are
  // in the browser only. One request takes DEFER_MAX items at most, so a larger draft goes in several
  // requests, one after the other, in the order of the draft; each is a record of its own. The items of
  // a request leave the draft when its answer says they are in force; the first request that is refused
  // or not answered ends the press, and the tray says how many items were recorded and how many are
  // still in the draft. An item another window changed meanwhile leaves the draft too (the record holds
  // what was sent), and the tray says which.
  async sendDefers() {
    const parts = draftParts(this.draft, this.stands);
    if (this.posting || defersState({ edit: this.edit, parts, posting: null }).off) return;
    const key = this.draftFor;
    const sent = parts.defers.map((entry) => ({ ...entry }));
    this.refused = null;
    this.sentChanged = null;
    this.begin('defers', sent);
    const done = { defer: 0, undefer: 0, items: 0, changed: [], read: false };
    let failure = null;
    for (const chunk of deferChunks(sent)) {
      const ids = chunk.map((entry) => entry.edgeId);
      let { payload, error } = await this.post('/api/review/defers', defersBody(chunk));
      if (key !== this.draftFor) { // the page shows another project now: nothing more of the old one's draft is sent
        if (payload && key) draftSettle(this.storage, key, ids);
        this.end();
        this.redraw();
        return;
      }
      let settled = [];
      if (payload) {
        const inForce = new Map(payload.result.inForce.map((item) => [item.edgeId, item.deferred]));
        settled = chunk.filter((entry) => inForce.get(entry.edgeId) === (entry.decision === 'defer'));
        done.defer += payload.result.defer;
        done.undefer += payload.result.undefer;
      } else if (lostAnswer(error)) {
        // No answer came: the work folder is read again and says which of the items are in force.
        this.checking = true;
        this.drawTray();
        const seen = await this.findDeferred(chunk);
        this.checking = false;
        done.read = true;
        if (key !== this.draftFor) {
          this.end();
          this.redraw();
          return;
        }
        settled = seen.failed ? [] : seen.done;
        failure = seen.failed ? { error: { code: 'UNREACHABLE', message: '' }, ids } : { lost: seen, ids };
      } else failure = { error, ids };
      done.changed.push(...changedAfter(settled, this.draft));
      for (const entry of settled) {
        this.draft.delete(entry.edgeId);
        this.notes.delete(entry.edgeId);
        this.sending.delete(entry.edgeId);
      }
      done.items += settled.length;
      if (settled.length) this.keep();
      if (failure) break;
      this.redraw(); // the counts of the tray follow each request
    }
    this.end();
    if (done.changed.length) this.sentChanged = done.changed;
    if (done.items && !done.read) this.refreshWork();
    const left = sent.length - done.items; // what the press was to send and is still in the draft
    if (failure && failure.error) {
      this.refuse('defers', failure.error, failure.ids, { recorded: done.items, left });
      return;
    }
    if (failure && left) {
      // The request that was not answered: what the work folder says of its items now.
      const F = S.review.refused.lost;
      const here = failure.lost.done.length;
      const unknown = failure.lost.unknown.length;
      const other = failure.lost.other.length; // deferred, with another note: not what this press asked for
      const apart = unknown + other;
      const words = [here || (apart && left > apart) ? F.defersSome(here, left - apart) : '', other ? F.defersOther(other) : '',
        unknown ? F.defersUnknown(unknown) : ''].filter(Boolean).join(' ');
      this.refuse('defers', { code: 'LOST', message: '' }, failure.ids, { recorded: done.items - here, left, ...(words ? { words } : {}) });
      return;
    }
    // (An item the answer does not name as in force as it was sent stays in the draft, and the page says so.)
    this.toast(failure ? S.review.refused.lost.defersSaved(failure.lost.done.length)
      : [S.review.defersSaved(done.defer, done.undefer), left ? S.review.defersKept(left) : ''].filter(Boolean).join(' '), 'info');
    this.redraw();
  }

  // No answer came to a request of [Save defers]. The work folder is read again before the page says
  // anything: the numbers and the list on screen (as after any change of the folder), and the deferred
  // list as far as it tells about the items that were sent: the lanes of their Edges, page by page,
  // LOST_PAGES pages at most. The lane of an Edge is the one the server gave in this reading (a row of a
  // list, or the Edge's own answer: noteEdge), never the one stored with the draft: storage does not
  // decide what the page says was written. An Edge no answer of this reading showed is asked for itself,
  // as the check of the draft does and within its bound (checkEdge, CHECK_DEFERS in one reading); an
  // item whose lane the server has not given could not be compared, and stays in the draft.
  // A defer counts as recorded only when the list shows its Edge deferred with the note that was sent: one
  // that is deferred with another note was recorded by somebody else, and stays in the draft with its note.
  // {done, kept, unknown, other} (review-batch.mjs lostDefers), or {failed}: the server could not be read.
  async findDeferred(sent) {
    this.refreshWork();
    const gen = this.generation;
    if (this.checked.gen !== gen) this.checked = { gen, batch: 0, defers: 0 };
    const asked = sent.filter((entry) => !this.lanes.has(entry.edgeId)).slice(0, Math.max(0, CHECK_DEFERS - this.checked.defers));
    const due = [...asked];
    for (const entry of asked) this.unchecked.delete(entry.edgeId); // asked again now: what an earlier try said no longer counts
    await Promise.all(Array.from({ length: Math.min(CHECK_AT_ONCE, due.length) }, async () => {
      for (let entry = due.shift(); entry; entry = due.shift()) await this.checkEdge(entry, gen);
    }));
    if (asked.some((entry) => this.unchecked.has(entry.edgeId))) return { failed: true };
    const laneOf = new Map(sent.map((entry) => [entry.edgeId, this.lanes.get(entry.edgeId) || null]));
    const lanes = [...new Set([...laneOf.values()].filter(Boolean))];
    const deferred = new Map(); // Edge -> the note of the record that defers it now
    const read = new Set();
    let pages = 0;
    try {
      for (const lane of lanes) {
        const { from, to, type } = laneParts(lane);
        for (let offset = 0; pages < LOST_PAGES; offset += PAGE) {
          pages += 1;
          const payload = await this.request('/api/find', { params: { kind: 'suggested_edges', view: 'deferred', limit: PAGE, offset, pair: `${from}-${to}`, type } });
          const { items, total } = payload.result;
          for (const row of items) deferred.set(row.id, row.defer && typeof row.defer.note === 'string' ? row.defer.note : null);
          if (!items.length || offset + items.length >= total) {
            read.add(lane);
            break;
          }
        }
      }
    } catch {
      return { failed: true };
    }
    return lostDefers(sent, deferred, (entry) => read.has(laneOf.get(entry.edgeId)));
  }

  // [Abandon], after its question was answered with yes: one request. The answer is the card as it is
  // now; a refusal is said on the card, and a batch that turned out to be closed is read again. When no
  // answer comes the card is read again before anything is said, and what it says of the batch is shown.
  async abandonBatch() {
    const shown = this.shownCard;
    if (this.posting || this.edit !== true || !this.armed || !shown || this.scope.kind !== 'batch' || this.scope.id !== shown.id) return;
    const key = this.draftFor;
    const { id } = shown;
    this.cardNotice = null;
    this.begin('abandon');
    let { payload, error } = await this.post(`/api/review/sessions/${encodeURIComponent(id)}/abandon`, {});
    let found = false;
    let read = null; // the card as the second reading has it, for a batch that was not abandoned
    if (error && lostAnswer(error) && key === this.draftFor) {
      this.checking = true;
      try {
        const card = await this.request(`/api/review/sessions/${encodeURIComponent(id)}`);
        found = card.result.state === 'abandoned';
        if (found) [payload, error] = [card, null];
        else [read, error] = [card, { code: 'LOST', message: '', details: { state: card.result.state } }];
      } catch (again) {
        error = again.code === 'NOT_FOUND' ? again : { code: 'UNREACHABLE', message: '' };
      }
    }
    this.end();
    this.armed = false;
    if (key !== this.draftFor) {
      this.redraw();
      return;
    }
    const here = this.scope.kind === 'batch' && this.scope.id === id && this.isOpen(); // the card that was pressed is still the one on screen
    if (error) {
      const refused = refusalOf('abandon', error);
      const F = S.review.refused;
      if (here) this.cardNotice = refused;
      else this.toast(`${['LOST', 'UNREACHABLE'].includes(refused.code) ? F.lost.title : F.title.abandon} ${refusalWords(refused, S, errorMessage)}`, 'error');
      if (read) this.refreshWork(read); // what the batch is now, as it was just read
      else if (error.code === 'SESSION_CLOSED' || error.code === 'NOT_FOUND') this.refreshWork(); // its state is not what the card says
      else if (error.code === 'GUI_BUSY') this.refreshSummary();
      this.redraw();
      return;
    }
    if (this.replaces && this.replaces.id === id) { // nothing is left to replace: the decisions stay, for Edges that are free again
      this.dropReplaces();
      this.keep();
    }
    if (found) this.toast(S.review.refused.lost.abandoned, 'info');
    this.refreshWork(payload);
    this.redraw();
  }

  // [Prepare again] (a batch that is open or needs re-prepare): its decisions go back into the tray,
  // those whose Edge still has the revision the batch saw. The others are left out and listed as
  // "decide again" (stored with the draft, so every window lists them). The next [Prepare batch] names
  // this batch as the one it replaces. A decision the tray already holds for an Edge stays as it is.
  // One batch is replaced at a time. While another one is being replaced and a decision of it was changed
  // or taken back here, the press changes nothing and the tray says why, where refusals stand: those
  // changes would go with the other batch's decisions. When none was changed the other batch is let go
  // (it keeps its decisions as it holds them), and the toast says so.
  prepareAgain() {
    const shown = this.shownCard;
    if (this.posting || this.edit !== true || !shown || !shown.payload.result.canPrepareAgain) return;
    const batch = shown.payload.result;
    const { kept, again } = restoreParts(batch);
    if (!kept.length) {
      this.toast(S.review.restoredNone, 'info');
      return;
    }
    const other = this.replaces && this.replaces.id !== batch.id ? this.replaces : null;
    const changed = other ? this.changedRestored().length : 0;
    if (changed) {
      this.refused = { ...refusalOf('again', { code: 'REPLACING', message: '' }, other.edgeIds), sessionId: other.id, hash8: other.hash8 || null, changed };
      this.redraw();
      return;
    }
    if (other) this.keepBatch();
    for (const entry of kept) if (!this.draft.has(entry.edgeId)) this.draft.set(entry.edgeId, entry);
    // What the card says of each Edge now is the newest the page has of it.
    for (const row of batch.decisions) {
      if (!row.current || !this.draft.has(row.edgeId)) continue;
      this.absent.delete(row.edgeId);
      this.known.set(row.edgeId, { revision: row.current.revision, status: row.current.status });
      this.recheck(row.edgeId, { quiet: true });
    }
    this.replaces = { id: batch.id, hash8: batch.hash8, edgeIds: kept.map((entry) => entry.edgeId), leftOut: again,
      holds: kept.map(({ edgeId, decision, revision, note }) => ({ edgeId, decision, revision, note })) };
    this.refused = null;
    this.keep();
    this.redraw();
    this.toast(S.review.restored(kept.length, again.length, other ? other.hash8 || other.id : null), 'info');
  }

  // "Keep that batch": the decisions [Prepare again] put back leave the tray, and nothing is replaced.
  // Those of them that were changed here (another decision, another note) go with the rest, as the button
  // says; a toast says how many, so that no change of the viewer goes without a word.
  keepBatch() {
    if (!this.replaces || this.posting) return;
    const { id, hash8 } = this.replaces;
    const dropped = this.changedRestored().filter((edgeId) => this.draft.has(edgeId)).length;
    for (const edgeId of this.replaces.edgeIds) {
      this.draft.delete(edgeId);
      this.unblock(edgeId);
    }
    this.dropReplaces();
    this.keep();
    this.redraw();
    if (dropped) this.toast(S.review.replaceDropped(hash8 || id, dropped), 'info');
  }

  // "Defer the whole lane" (a related_to lane): a defer for every Edge of the lane goes into the draft,
  // read page by page from the server. A row that has a decision keeps it, and so does one whose
  // decision is on its way. Nothing is recorded: the tray counts the defers and [Save defers] sends
  // them. The viewer who moved on meanwhile gets nothing.
  async deferLane() {
    const target = this.target();
    if (this.laneAsking !== null || !target.params || target.params.view !== 'queue') return;
    const gen = this.generation;
    const list = listOf(target.params);
    const wanted = () => gen === this.generation && this.isOpen() && this.laneAsking === list && Boolean(this.target().params) && listOf(this.target().params) === list;
    this.laneAsking = list;
    this.drawListHead();
    const rows = [];
    let failure = null;
    try {
      for (let offset = 0; ; offset += PAGE) {
        const payload = await this.request('/api/find', { params: { ...target.params, offset } });
        if (!wanted()) return;
        const { items, total } = payload.result;
        rows.push(...items);
        if (!items.length || offset + items.length >= total) break;
      }
    } catch (error) {
      failure = error;
    } finally {
      if (this.laneAsking === list) this.laneAsking = null;
      this.drawListHead();
    }
    if (failure) {
      if (failure.code !== 'ABORTED') this.toast(errorMessage(failure.code, failure.message), 'error');
      this.onFailure(failure);
      return;
    }
    let added = 0;
    for (const row of rows) {
      if (this.draft.has(row.id) || this.sending.has(row.id) || !toggles('queue', row.status).includes('defer')) continue;
      this.draft.set(row.id, { edgeId: row.id, decision: 'defer', revision: row.revision, note: this.notes.get(row.id) || '', ...namesOf(row) });
      this.notes.delete(row.id);
      added += 1;
    }
    for (const row of rows) this.noteEdge(row, { quiet: true }); // each was read just now: none has to be read one by one
    this.keep();
    this.redraw();
    this.toast(S.review.laneDeferred(added, rows.length - added), 'info');
  }
}
