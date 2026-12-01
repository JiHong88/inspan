// The decisions of the Review tab's screen (review.mjs ReviewScreen): a toggle pressed, and the drafted
// decisions held against the model as this reading shows it (each Edge checked once, the Edges a batch holds).
// Methods of the screen: review.mjs puts them on its prototype, so `this` is the screen.
import { S } from './i18n.mjs';
import { BATCH_DECISIONS, sameSent } from './review-batch.mjs';
import { CHECK_AT_ONCE, CHECK_DEFERS, HELD_PAGES, LANE, PAGE, draftCheck, draftStale, draftWrite, namesOf, reverses, toggles } from './review-rules.mjs';

export class ReviewDecisions {
  // --- decisions --------------------------------------------------------------------------------------
  // A toggle: the pressed decision pressed again takes the decision back. Only a decision marked
  // "check again" is kept by that press, now for the revision on screen; while the list is being read
  // again no mark is known, and the press does what the button shows. The note stays with the Edge:
  // another decision keeps it, and the note of a decision taken back is kept by the page (not stored:
  // there is no decision to store it with) and given back when the Edge is decided again.
  // A decision whose request is on its way cannot be changed in this window: the press does nothing
  // (the row says that it is being prepared). The entry keeps the names of its row (entryNames).
  // A row of the batched list is decided like any other when its decision was put back by [Prepare
  // again]; taking the last of those decisions back ends the replacing, and a toast says so.
  decide(edge, decision) {
    const view = this.page ? this.page.result.view : 'queue';
    if (this.sending.has(edge.id)) return;
    if (!toggles(view, edge.status, { restored: this.restored(edge.id) }).includes(decision)) return;
    const entry = this.draft.get(edge.id);
    const again = this.checks.get(edge.id) === 'changed';
    if (entry && entry.decision === decision && !again) {
      if (entry.note) this.notes.set(edge.id, entry.note);
      this.draft.delete(edge.id);
    } else {
      const chosen = { edgeId: edge.id, decision, revision: edge.revision, note: entry ? entry.note : this.notes.get(edge.id) || '', ...namesOf(edge) };
      this.notes.delete(edge.id);
      this.draft.set(edge.id, chosen);
      // Judged by the newest this reading showed of the Edge (a newer revision than the one decided on may
      // have been shown since). A row of the reading before, pressed while the list is read again, has
      // nothing to be judged by yet: the new list says, or the check of the Edges it does not show.
      this.recheck(edge.id, { quiet: true });
    }
    this.unblock(edge.id);
    const ended = this.keep();
    if (this.rows.has(edge.id)) this.select(edge.id);
    this.refreshEdge(edge.id);
    if (ended) this.replaceEnded();
  }

  // The draft is stored as it is now, with the batch the next one replaces. That batch is only
  // replaced by decisions [Prepare again] took from it: when none of them is left, nothing replaces it
  // (true: this call ended the replacing). A refusal has nothing to be about when the draft is empty.
  keep() {
    const ended = Boolean(this.replaces) && !this.replaces.edgeIds.some((edgeId) => this.draft.has(edgeId));
    if (ended) this.dropReplaces();
    if (!this.draft.size) this.refused = null;
    this.saved = this.draftFor !== null && draftWrite(this.storage, this.draftFor, this.draft, this.replaces);
    this.stale = !this.saved && this.draftFor !== null && draftStale(this.storage, this.draftFor);
    return ended;
  }

  // (What a refused [Prepare again] said of the batch being replaced goes with the replacing.)
  dropReplaces() {
    this.replaces = null;
    if (this.refused && this.refused.code === 'REPLACING') this.refused = null;
  }

  // The Edges of the batch being replaced whose decision is not what that batch holds any more: another
  // decision, another note, another revision, or taken back. (An Edge the stored draft tells nothing of
  // counts as changed: nothing of it is dropped without a word.)
  changedRestored() {
    const holds = new Map((this.replaces.holds || []).map((row) => [row.edgeId, row]));
    return this.replaces.edgeIds.filter((edgeId) => !holds.has(edgeId) || !sameSent(this.draft.get(edgeId), holds.get(edgeId)));
  }

  // The last decision [Prepare again] put back was taken back by hand: the old batch stays as it is. The
  // rows of the batched list lose the buttons they had for that, and a toast says what happened.
  replaceEnded() {
    for (const drawn of this.rows.values()) drawn.update();
    if (this.shown) this.shown.update();
    this.drawTray();
    this.toast(S.review.replaceEnded, 'info');
  }

  // The decision on an Edge was changed or taken back: what the server said of the one that was sent
  // is not about the draft any more. A refusal that named Edges alone goes with the last of them, and
  // one about a note with the decision that note belonged to.
  unblock(edgeId) {
    const refused = this.refused;
    if (!refused) return;
    if (refused.noteOf === edgeId) {
      this.refused = null;
      return;
    }
    if (!refused.blocked.delete(edgeId)) return;
    if (refused.code === 'REVIEW_BLOCKED' && !refused.cycle && !refused.blocked.size) this.refused = null;
  }

  // Redraws what shows this Edge's decision: its row, the rows it is the reverse of, the evidence, the tray.
  refreshEdge(edgeId) {
    const shows = (edge) => edge.id === edgeId || reverses(edge).some((reverse) => reverse.id === edgeId);
    for (const drawn of this.rows.values()) if (shows(drawn.row)) drawn.update();
    if (this.shown && shows(this.shown.edge)) this.shown.update();
    this.drawTray();
  }

  // What the server says about an Edge now (a list row or an evidence answer). Two answers of one
  // reading can show two revisions when the model changed between them: the newer one stands. (Two
  // answers with the same revision say the same of the Edge, so which of them is kept makes no difference.)
  noteEdge(edge, { quiet = false } = {}) {
    const before = this.known.get(edge.id);
    if (!before || edge.revision >= before.revision) this.known.set(edge.id, { revision: edge.revision, status: edge.status });
    if (typeof edge.lane === 'string' && LANE.test(edge.lane)) this.lanes.set(edge.id, edge.lane);
    this.recheck(edge.id, { quiet });
  }

  // Compares the drafted decision on an Edge with the newest the server showed of it in this reading
  // (an Edge it said it does not have is gone). An Edge not asked about yet stays unjudged.
  recheck(edgeId, { quiet = false } = {}) {
    const entry = this.draft.get(edgeId);
    const known = this.known.get(edgeId);
    if (!entry || !(known || this.absent.has(edgeId))) return;
    const state = known ? draftCheck(entry, known) : 'gone';
    if (this.checks.get(edgeId) === state) return;
    this.checks.set(edgeId, state);
    if (!quiet) this.refreshEdge(edgeId);
  }

  // Drafted Edges the pages read so far did not show are compared with the server, so that each is known
  // to be as the viewer saw it, changed ("check again"), out of the queue, or in a batch. One pass per
  // reading, while the tab is open, and a bounded one: first the batched list (which Edges a batch holds:
  // readHeld), then the Edges one by one, a few at a time (dueChecks says which). What is not asked about
  // is left to the server, which checks every item when it is sent, and the tray says how many those are.
  // The rows and the tray are drawn once, when the pass is over: not once for every answer.
  async verifyDrafts() {
    const gen = this.generation;
    if (this.verify === gen) return;
    this.verify = gen;
    let asked = false;
    try {
      asked = await this.readHeld(gen);
      if (gen !== this.generation) return;
      for (let due = this.dueChecks(gen); due.length && this.isOpen(); due = this.dueChecks(gen)) {
        asked = true;
        // A few requests at a time; each takes the next Edge when its answer is here. None is asked for
        // once the viewer left the tab or the model is being read again.
        const next = () => (gen === this.generation && this.isOpen() ? due.shift() : undefined);
        await Promise.all(Array.from({ length: Math.min(CHECK_AT_ONCE, due.length) }, async () => {
          for (let entry = next(); entry; entry = next()) await this.checkEdge(entry, gen);
        }));
        if (gen !== this.generation) return;
      }
      // The numbers may have come while those Edges were asked for (the list was here before them, and the
      // pass the numbers asked for found this one on its way): which Edges the batches hold is asked now.
      if (await this.readHeld(gen)) asked = true;
    } finally {
      if (this.verify === gen) this.verify = null;
      if (gen === this.generation && (asked || this.skipped !== this.skippedDrawn)) {
        for (const drawn of this.rows.values()) drawn.update();
        if (this.shown) this.shown.update();
        this.drawTray();
      }
    }
  }

  // The drafted Edges the check asks about next: those nothing of this reading showed, at most as many
  // decisions as one batch holds (confirm, reject and reopen come first: a batch is what compile takes)
  // and at most CHECK_DEFERS defers and undefers, counted over the whole reading as they are asked about
  // (checkEdge). `skipped` is what is left.
  dueChecks(gen) {
    if (this.checked.gen !== gen) this.checked = { gen, batch: 0, defers: 0 };
    // (An Edge another batch holds is not asked about: its decision is not sent. One the batch being
    // replaced holds is: that batch lets go of it. Nor is one whose request is on its way: the answer
    // takes it out of the draft, or the refusal has it compared then.)
    const pending = [...this.draft.values()].filter((item) => !this.checks.has(item.edgeId) && !this.unchecked.has(item.edgeId) && this.standing(item.edgeId) !== 'held'
      && !this.sending.has(item.edgeId));
    const most = this.summary && Number.isInteger(this.summary.batchMax) ? this.summary.batchMax : PAGE;
    const batch = pending.filter((item) => BATCH_DECISIONS.includes(item.decision)).slice(0, Math.max(0, most - this.checked.batch));
    const defers = pending.filter((item) => !BATCH_DECISIONS.includes(item.decision)).slice(0, Math.max(0, CHECK_DEFERS - this.checked.defers));
    this.skipped = pending.length - batch.length - defers.length;
    return [...batch, ...defers];
  }

  async checkEdge(entry, gen) {
    const { edgeId } = entry;
    this.checked[BATCH_DECISIONS.includes(entry.decision) ? 'batch' : 'defers'] += 1;
    try {
      const payload = await this.request(`/api/review/edges/${encodeURIComponent(edgeId)}`);
      if (gen !== this.generation) return;
      this.noteEdge(payload.result.edge, { quiet: true });
    } catch (error) {
      if (gen !== this.generation) return;
      if (error.code === 'NOT_FOUND') { // the Edge is gone, or one of its Nodes is
        this.absent.add(edgeId);
        this.recheck(edgeId, { quiet: true });
      } else this.unchecked.add(edgeId); // not known in this reading; the next one asks again
    }
  }

  // Which Edges a batch holds, for a draft that has decisions and a work folder that has batches: the
  // batched list is read, HELD_PAGES pages at most, once per reading, and once more with each move to a
  // list while a drafted decision stands "in another batch" (heldDue: that batch may be closed by now). A
  // drafted decision on such an Edge is not sent (standing). A list that was read to its end is all there
  // is to know: an Edge it does not name is free again. What lies beyond those pages, or a read that
  // fails, is the server's to say at the press: its refusal names the batch. true: something was asked.
  async readHeld(gen) {
    if (!this.draft.size || !this.fresh || !this.isOpen()) return false;
    const again = this.heldDue && this.scope.kind !== 'batch';
    if (!again && (this.heldRead === gen || !(this.summary.views.batched > 0))) return false;
    this.heldRead = gen;
    this.heldDue = false;
    const seen = new Map();
    for (let page = 0; page < HELD_PAGES; page += 1) {
      let payload;
      try {
        payload = await this.request('/api/find', { params: { kind: 'suggested_edges', view: 'batched', limit: PAGE, offset: page * PAGE } });
      } catch {
        return true;
      }
      if (gen !== this.generation) return true;
      const { items, total } = payload.result;
      for (const row of items) {
        seen.set(row.id, { id: row.session.id, state: row.session.state, decision: row.session.decision });
        this.heldBy.set(row.id, seen.get(row.id));
        this.noteEdge(row, { quiet: true });
      }
      if (!items.length || (page + 1) * PAGE >= total) {
        this.heldBy = seen; // read to its end: what the page knew of other Edges is not true any more
        this.dropOverlaps();
        break;
      }
    }
    return true;
  }

  // Batches that are closed (applied, abandoned or replaced: `ids`) hold no Edge: the Edges this page had
  // marked as held by one of them are free again. true: there was one.
  freeHeld(ids) {
    let freed = false;
    for (const [edgeId, holder] of this.heldBy) if (ids.has(holder.id)) freed = this.heldBy.delete(edgeId) || freed;
    if (freed) this.dropOverlaps();
    return freed;
  }

  // A refusal that said "already in a batch" of an Edge is not about the draft any more once a reading of
  // the work folder shows that this batch does not hold the Edge: that reason goes, and with the last
  // reason of its Edge the line, and with the last line the refusal (unblock).
  dropOverlaps() {
    if (!this.refused) return;
    for (const [edgeId, items] of [...this.refused.blocked]) {
      const holder = this.heldBy.get(edgeId);
      const rest = items.filter((item) => item.reason !== 'overlap' || (Boolean(holder) && holder.id === item.sessionId));
      if (rest.length === items.length) continue;
      if (rest.length) this.refused.blocked.set(edgeId, rest);
      else this.unblock(edgeId);
    }
  }
}
