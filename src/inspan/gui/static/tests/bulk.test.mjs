// The shared /api/bulk loader: one request for callers that ask together, one kept answer per
// snapshot, and no kept failure.
import assert from 'node:assert/strict';
import test from 'node:test';

import { ApiError } from '../api.mjs';
import { BulkLoader, unreadable } from '../bulk.mjs';

// A fetch stand-in whose answers the test settles by hand.
function fake() {
  const calls = [];
  const fetchBulk = () => new Promise((resolve, reject) => calls.push({ resolve, reject }));
  return { calls, loader: new BulkLoader(fetchBulk) };
}
const payload = (snapshot, revision = 1) => ({ result: { ledgerRevision: revision }, gui: { snapshotHash: snapshot } });

test('callers that ask while a request is in flight share it, and later callers get the kept answer', async () => {
  const { calls, loader } = fake();
  const first = loader.load();
  const second = loader.load();
  assert.equal(calls.length, 1, 'two parts of a screen that ask together make one request');
  calls[0].resolve(payload('h1'));
  assert.equal(await first, await second);
  assert.equal((await loader.load()).gui.snapshotHash, 'h1');
  assert.equal(calls.length, 1, 'a later caller on the same snapshot reuses the answer');
});

test('the kept answer belongs to one snapshot: another snapshot, force or invalidate asks again', async () => {
  const { calls, loader } = fake();
  const first = loader.load();
  calls[0].resolve(payload('h1'));
  await first;
  await loader.load({ snapshot: 'h1' });
  assert.equal(calls.length, 1);
  const moved = loader.load({ snapshot: 'h2' });
  assert.equal(calls.length, 2, 'the model moved on: the map of the old snapshot is not reused');
  calls[1].resolve(payload('h2', 2));
  assert.equal((await moved).result.ledgerRevision, 2);
  const forced = loader.load({ force: true });
  assert.equal(calls.length, 3);
  calls[2].resolve(payload('h2', 3));
  await forced;
  loader.invalidate();
  loader.load();
  assert.equal(calls.length, 4);
});

test('a forced read never answers with a request that was already on its way', async () => {
  const { calls, loader } = fake();
  const first = loader.load(); // the Overview's read, still running
  const forced = loader.load({ force: true }); // the model changed and the viewer asked for a refresh
  const forcedToo = loader.load({ force: true });
  assert.notEqual(forced, first, 'the refresh does not take the answer computed before it was asked');
  assert.equal(forced, forcedToo, 'callers that refresh together share the one read that follows');
  assert.equal(loader.load(), first, 'a caller that only wants the map still shares the running read');
  assert.equal(calls.length, 1, 'the second read waits for the first: one at a time through the server\'s gate');
  calls[0].resolve(payload('snap1'));
  assert.equal((await first).gui.snapshotHash, 'snap1');
  await Promise.resolve();
  assert.equal(calls.length, 2);
  calls[1].resolve(payload('snap2', 2));
  assert.equal((await forced).gui.snapshotHash, 'snap2');
  assert.equal((await loader.load()).gui.snapshotHash, 'snap2', 'the fresh answer is the one kept');
  assert.equal(calls.length, 2);

  // The read on its way fails: the refresh still gets its own read.
  const running = loader.load({ force: true });
  const refresh = loader.load({ force: true });
  calls[2].reject({ code: 'STORE_BUSY', message: 'busy' });
  await assert.rejects(running, { code: 'STORE_BUSY' });
  await Promise.resolve();
  assert.equal(calls.length, 4);
  calls[3].resolve(payload('snap3', 3));
  assert.equal((await refresh).gui.snapshotHash, 'snap3');

  // A caller that asks again when the older read ends (the overview does, for its own snapshot)
  // started after the refresh was asked: the refresh shares that read instead of adding a third.
  const older = loader.load({ force: true });
  const newer = loader.load({ force: true });
  older.then(() => { loader.load({ snapshot: 'snap5' }); });
  calls[4].resolve(payload('snap4', 4));
  await older;
  await Promise.resolve();
  assert.equal(calls.length, 6);
  calls[5].resolve(payload('snap5', 5));
  assert.equal((await newer).gui.snapshotHash, 'snap5');
  assert.equal(calls.length, 6);
});

test('a failed read rejects every waiting caller, is not kept, and the next call recovers', async () => {
  const { calls, loader } = fake();
  const a = loader.load();
  const b = loader.load();
  calls[0].reject({ code: 'INVALID_INPUT', message: 'input file not found: ledger.json' });
  await assert.rejects(a, { code: 'INVALID_INPUT' });
  await assert.rejects(b, { code: 'INVALID_INPUT' });
  const again = loader.load();
  assert.equal(calls.length, 2, 'the failure was not cached');
  calls[1].resolve(payload('h1'));
  assert.equal((await again).gui.snapshotHash, 'h1');
  await loader.load();
  assert.equal(calls.length, 2, 'the answer that followed the failure is kept');
});

test('a refresh that fails drops the earlier answer instead of serving it as current', async () => {
  const { calls, loader } = fake();
  const first = loader.load();
  calls[0].resolve(payload('h1'));
  await first;
  const refresh = loader.load({ force: true });
  calls[1].reject({ code: 'INVALID_INPUT', message: 'gone' });
  await assert.rejects(refresh);
  const next = loader.load();
  assert.equal(calls.length, 3);
  calls[2].resolve(payload('h1'));
  await next;
});

test('a payload without a snapshot hash is kept for any snapshot', async () => {
  const { calls, loader } = fake();
  const first = loader.load();
  calls[0].resolve({ result: null, gui: {} }); // a server started without --ledger
  await first;
  await loader.load({ snapshot: 'anything' });
  assert.equal(calls.length, 1);
  const forced = loader.load({ force: true });
  calls[1].resolve({ result: null, gui: {} });
  await forced;
  assert.equal(calls.length, 2);
});

// The server answers a ledger it cannot read with 200, result null and gui.unavailable (the lists' shape).
const unreadableAnswer = (error) => ({ result: null, gui: { cli: 'inspan bulk status ledger.json --index index.json',
  unavailable: { state: 'ledger_unreadable', cli: null, error } } });

test('a 200 answer that the ledger cannot be read rejects with its error, is not kept, and the next call recovers', async () => {
  const { calls, loader } = fake();
  const first = loader.load();
  calls[0].resolve(payload('h1'));
  await first;
  const refresh = loader.load({ force: true });
  calls[1].resolve(unreadableAnswer({ code: 'INVALID_LEDGER', message: 'ledger.json: not a ledger' }));
  await assert.rejects(refresh, (error) => error instanceof ApiError && error.status === 200
    && error.code === 'INVALID_LEDGER' && error.message === 'ledger.json: not a ledger');
  const again = loader.load({ snapshot: 'h1' });
  assert.equal(calls.length, 3, 'neither the failure nor the answer before it is kept');
  calls[2].resolve(payload('h1', 2));
  assert.equal((await again).result.ledgerRevision, 2);
});

test('an answer without a ledger (no_ledger) is an answer, and only ledger_unreadable is a failure', async () => {
  const { calls, loader } = fake();
  const none = { result: null, gui: { unavailable: { state: 'no_ledger', cli: 'inspan gui --ledger <ledger>', error: null } } };
  const first = loader.load();
  calls[0].resolve(none);
  assert.equal(await first, none);
  assert.equal(await loader.load(), none);
  assert.equal(calls.length, 1, 'kept like any answer');
  assert.equal(unreadable(none), null);
  assert.equal(unreadable(payload('h1')), null);
  assert.deepEqual(unreadable(unreadableAnswer(null)), { code: 'INVALID_INPUT', message: 'ledger_unreadable' });
});
