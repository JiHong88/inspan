// The one loader for /api/bulk (the ledger's progress and its source map); no other module asks
// the server for it. Only the Overview reads it, when that tab is opened and after its own answer:
// the page's start and the other tabs never do. Callers that ask at the same time share one request,
// and the answer is kept for the snapshot it was computed on. A failed read is never kept: the next
// caller asks again, so the page recovers once the ledger or index file is back. The Documents tab
// does not need it: /api/exports names the ledger and the index (gui.sourceMap), so its source-map
// report stays listed and a failed read shows in the preview.
import { api, ApiError } from './api.mjs';

// The CLI error of an answer whose ledger or index cannot be read (200, result null, `gui.unavailable`
// state `ledger_unreadable`), or null. The loader turns it into a failed read; `no_ledger` is an answer.
export const unreadable = (payload) => {
  const why = payload && payload.gui && payload.gui.unavailable;
  if (!why || why.state !== 'ledger_unreadable') return null;
  return why.error || { code: 'INVALID_INPUT', message: 'ledger_unreadable' };
};

export class BulkLoader {
  // `fetchBulk()` resolves with the /api/bulk payload ({result, gui}) or rejects with its error. An
  // answer that the ledger cannot be read (200 `ledger_unreadable`) rejects too, with its error.
  constructor(fetchBulk) {
    this.fetchBulk = fetchBulk;
    this.entry = null; // { payload, snapshot } of the last successful read
    this.inflight = null; // the request every caller is waiting on
    this.fresh = null; // the read that follows it, for callers that asked for a fresh one meanwhile
  }

  // The payload, shared by every caller: treat it as read-only. A kept answer is returned when it
  // was computed on `snapshot` (a snapshotHash; null takes whatever is kept) and `force` is off.
  // `force` answers with a read that started after the call: a request already on its way may have
  // been computed before the refresh that asks, so one more read follows it (one for all such callers).
  // Rejects with the request's error.
  load({ snapshot = null, force = false } = {}) {
    if (this.inflight && force) {
      if (!this.fresh) {
        const after = () => {
          this.fresh = null;
          return this.inflight || this.load({ force: true }); // a read begun since then is as fresh
        };
        this.fresh = this.inflight.then(after, after);
      }
      return this.fresh;
    }
    if (this.inflight) return this.inflight;
    const kept = this.entry;
    if (kept && !force && (!snapshot || !kept.snapshot || kept.snapshot === snapshot)) return Promise.resolve(kept.payload);
    const request = this.fetchBulk().then((payload) => {
      const why = unreadable(payload);
      if (why) {
        this.entry = null; // as a failed read: nothing kept, the next caller asks again
        throw new ApiError(200, why.code, why.message, why);
      }
      this.entry = { payload, snapshot: (payload.gui && payload.gui.snapshotHash) || null };
      return payload;
    }, (error) => {
      this.entry = null; // a stale success must not outlive a failed refresh
      throw error;
    });
    this.inflight = request;
    const settle = () => { if (this.inflight === request) this.inflight = null; };
    request.then(settle, settle);
    return request;
  }

  // Drop the kept answer; the next load() asks the server.
  invalidate() {
    this.entry = null;
  }
}

export const bulkLoader = new BulkLoader(() => api('/api/bulk'));
export const loadBulk = (options) => bulkLoader.load(options);
// The model changed and the page was read again: the kept answer is dropped without a request, and
// whoever shows /api/bulk next asks for it then.
export const dropBulk = () => bulkLoader.invalidate();
