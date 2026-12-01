import assert from 'node:assert/strict';
import test from 'node:test';

import { ApiError, READ_TIMEOUT, RETRY_DELAYS, WRITE_TIMEOUT, api, query, retryDelay, shouldRetry } from '../api.mjs';

const response = (status, body) => ({ ok: status < 400, status, json: async () => body });

test('only reads retry, only on busy codes, at most five times', () => {
  assert.equal(shouldRetry('GET', 'STORE_BUSY', 0), true);
  assert.equal(shouldRetry('GET', 'GUI_BUSY', 4), true);
  assert.equal(shouldRetry('GET', 'STORE_BUSY', 5), false);
  assert.equal(shouldRetry('POST', 'STORE_BUSY', 0), false);
  assert.equal(shouldRetry('GET', 'RECOVERY_REQUIRED', 0), false);
  assert.deepEqual(RETRY_DELAYS, [500, 1000, 2000, 4000, 8000]);
  assert.equal(retryDelay(9), 8000);
});

test('query strings repeat arrays and drop empty values', () => {
  assert.equal(query({ changedPath: ['/a', '/b'], layer: '', depth: 2, none: null }), '?changedPath=%2Fa&changedPath=%2Fb&depth=2');
  assert.equal(query({}), '');
});

test('a busy read is retried with backoff and then succeeds', async () => {
  const calls = [];
  const waits = [];
  const fetchImpl = async (url, init) => {
    calls.push([url, init.method, init.headers['X-Inspan-Token']]);
    return calls.length < 3 ? response(423, { error: { code: 'STORE_BUSY', message: 'busy' } }) : response(200, { result: 1 });
  };
  const result = await api('/api/edges', { params: { status: 'confirmed' }, fetchImpl, wait: async (ms) => waits.push(ms) });
  assert.deepEqual(result, { result: 1 });
  assert.deepEqual(waits, [500, 1000]);
  assert.equal(calls[0][0], '/api/edges?status=confirmed');
});

test('writes are never retried and errors keep the server envelope', async () => {
  let count = 0;
  const fetchImpl = async () => { count += 1; return response(423, { error: { code: 'STORE_BUSY', message: 'busy' } }); };
  await assert.rejects(api('/api/export', { method: 'POST', body: {}, fetchImpl, wait: async () => {} }),
    (error) => error instanceof ApiError && error.code === 'STORE_BUSY' && error.status === 423);
  assert.equal(count, 1);
  const missing = async () => response(404, { error: { code: 'NOT_FOUND', message: 'unknown node n_x' } });
  await assert.rejects(api('/api/nodes/n_x', { fetchImpl: missing }), (error) => error.code === 'NOT_FOUND');
  const offline = async () => { throw new TypeError('connection refused'); };
  await assert.rejects(api('/api/project', { fetchImpl: offline }), (error) => error.code === 'NETWORK');
});

test('a read gives up after five busy retries', async () => {
  let count = 0;
  const fetchImpl = async () => { count += 1; return response(423, { error: { code: 'GUI_BUSY', message: 'busy' } }); };
  await assert.rejects(api('/api/project', { fetchImpl, wait: async () => {} }), (error) => error.code === 'GUI_BUSY');
  assert.equal(count, 6);
});

test('an error keeps what the server said beside the code and the message; a write that is refused is sent once', async () => {
  const blocked = { code: 'REVIEW_BLOCKED', message: '1 of 2 decisions cannot be prepared; nothing was written',
    blocked: [{ edgeId: 'e_moved', reason: 'revision', revision: 1, currentRevision: 2 }], cycle: null };
  let count = 0;
  const fetchImpl = async (url, init) => { count += 1; assert.equal(init.method, 'POST'); return response(409, { error: blocked }); };
  await assert.rejects(api('/api/review/sessions', { method: 'POST', body: { decisions: [] }, fetchImpl, wait: async () => {} }), (error) => {
    assert.equal(error.status, 409);
    assert.equal(error.code, 'REVIEW_BLOCKED');
    assert.equal(error.message, blocked.message);
    assert.deepEqual(error.details, blocked, 'the fields a code carries beyond the two');
    return true;
  });
  assert.equal(count, 1);
  for (const code of ['GUI_BUSY', 'STORE_BUSY']) {
    count = 0;
    const busy = async () => { count += 1; return response(423, { error: { code, message: 'busy' } }); };
    await assert.rejects(api('/api/review/defers', { method: 'POST', body: { items: [] }, fetchImpl: busy, wait: async () => {} }), (error) => error.code === code);
    assert.equal(count, 1, `${code}: a POST is never sent a second time by the page itself`);
  }
  const plain = async () => ({ ok: false, status: 502, json: async () => { throw new Error('not json'); } });
  await assert.rejects(api('/api/project', { fetchImpl: plain }), (error) => error.code === 'INTERNAL_ERROR' && error.details === null);
  const offline = async () => { throw new TypeError('connection refused'); };
  await assert.rejects(api('/api/project', { fetchImpl: offline }), (error) => error.code === 'NETWORK' && error.details === null);
  assert.equal(new ApiError(0, 'ABORTED', 'x').details, null);
});

test('a request that writes is given up after 60 s, a read after 30 s: a batch the server is still writing is not called lost at half the time', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  // A server that never answers: the request ends when the page gives it up.
  const hanging = (url, init) => new Promise((resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
  });
  const turn = () => new Promise((resolve) => { setImmediate(resolve); });
  const ends = (request) => {
    const state = { how: null };
    request.then(() => { state.how = 'answered'; }, (error) => { state.how = error.code; });
    return state;
  };
  const read = ends(api('/api/review/summary', { fetchImpl: hanging }));
  const write = ends(api('/api/review/sessions', { method: 'POST', body: { decisions: [] }, fetchImpl: hanging }));
  assert.deepEqual([READ_TIMEOUT, WRITE_TIMEOUT], [30000, 60000]);
  t.mock.timers.tick(READ_TIMEOUT - 1);
  await turn();
  assert.deepEqual([read.how, write.how], [null, null]);
  t.mock.timers.tick(1);
  await turn();
  assert.deepEqual([read.how, write.how], ['TIMEOUT', null], 'the read is given up; the write still waits');
  t.mock.timers.tick(WRITE_TIMEOUT - READ_TIMEOUT - 1);
  await turn();
  assert.equal(write.how, null);
  t.mock.timers.tick(1);
  await turn();
  assert.equal(write.how, 'TIMEOUT');
});
