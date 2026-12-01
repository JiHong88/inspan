// The stand-ins the Review tab's tests share: a small model, a server that answers from it as the
// contract says (review-contract.json) and holds the page to it, the browser's storage, its address and
// its timers, and the screen mounted on the stand-in DOM.
import assert from 'node:assert/strict';

import { DRAFT_KEY, ReviewScreen } from '../review.mjs';
import { flushFocus, installDom, settled } from './fake-dom.mjs';
import { CONTRACT, answerFaults, errorFaults, errorSample, requestFaults, routeOf, sample, strict } from './review-contract.mjs';

// --- a small model and a server that answers from it, as the contract says ---------------------------
// Every answer starts as a copy of a sample of review-contract.json, the file the real routes are held
// to (tests/test_gui_review.py): a field the server gains is here at once, one it renames or drops
// fails the tests that still build or read the old one.
export const QUEUE = sample('find', 'a page of the queue');
export const SUMMARY = sample('summary', 'a batch could be prepared');
export const EVIDENCE = sample('edge', 'an Edge whose ChangeSet cites a document part and a code file');
export const like = (part, fields) => ({ ...structuredClone(part), ...fields });
export const node = (id, layer, key, title) => like(QUEUE.result.items[0].from, { id, key, title, layer, type: 'requirement', lifecycle: 'draft' });
export const HUB1 = node('n_hub1', 'L1', 'BIZ-001', 'Outbound flow');
export const HUB2 = node('n_hub2', 'L1', 'BIZ-002', 'Return rules');
export const REQ_A = node('n_reqa', 'L2', 'PRD-001', 'Return intake');
export const REQ_B = node('n_reqb', 'L2', 'PRD-002', 'Wave picking');
export const REQ_C = node('n_reqc', 'L2', 'PRD-003', 'Label print');
export const FLOW_D = node('n_flowd', 'L3', 'UX-001', 'Picking screen');
export const FLOW_E = node('n_flowe', 'L3', 'UX-002', 'Packing screen');

export function edgeRow(id, from, to, extra = {}) {
  const type = extra.type || 'depends_on';
  return like(QUEUE.result.items[0], { id, revision: 1, type, status: 'suggested', from, to, reason: `reason of ${id}`, reasonTruncated: false, gain: 0, fillsEmpty: false,
    reverse: null, reverseOthers: [], hub: to.id, hubGain: 0, hubRows: 1, lane: `${from.layer}-${to.layer}-${type}`,
    why: [type === 'related_to' ? 'related_last' : 'propagates'], ...extra });
}

export function lane(from, to, type, suggested, confirmed = 0, rejected = 0, extra = {}) {
  const all = suggested + confirmed + rejected;
  return like(SUMMARY.result.lanes[0], { id: `${from}-${to}-${type}`, from, to, type, suggested, confirmed, rejected, remaining: suggested,
    progress: all ? Math.round(((confirmed + rejected) / all) * 10000) / 10000 : 0, place: null, ...extra });
}

// The queue in the server's order. The ids and the gains are out of order on purpose: a client
// that sorted by either would show another order than this one.
export function model() {
  return {
    // What is left of a lane is not what is suggested in it: three suggested Edges of the second lane and
    // both of the third are set aside (the deferred and batched lists of the next stage), so the third has
    // nothing left. The second lane's progress is the server's number, on purpose not what the counts give.
    lanes: [lane('L2', 'L1', 'depends_on', 3, 5, 1), lane('L3', 'L1', 'depends_on', 4, 1, 0, { remaining: 1, progress: 0.45 }),
      lane('L1', 'L0', 'depends_on', 2, 4, 0, { remaining: 0 }), lane('L3', 'L2', 'related_to', 2, 0, 0)],
    queue: [
      edgeRow('e_c3', REQ_A, HUB1, { gain: 1, hubGain: 5, hubRows: 2, why: ['propagates', 'hub_gain', 'gain'] }),
      edgeRow('e_a1', REQ_B, HUB1, { gain: 5, hubGain: 5, hubRows: 2, fillsEmpty: true, why: ['propagates', 'hub_gain', 'gain'] }),
      edgeRow('e_b2', REQ_C, HUB2, { gain: 3, hubGain: 3, why: ['propagates', 'hub_gain', 'gain'] }),
      edgeRow('e_d4', FLOW_D, HUB1),
      edgeRow('e_f6', FLOW_D, REQ_A, { type: 'related_to' }),
      edgeRow('e_e5', FLOW_E, REQ_A, { type: 'related_to' }),
    ],
    rejected: [edgeRow('e_r1', REQ_C, HUB1, { status: 'rejected' })],
    deferred: [], // rows of view=deferred, each with its `defer`
    batched: [], // rows of view=batched, each with its `session`
    sessions: [], // the cards of the work folder, in the order the list gives them
    batchMax: CONTRACT.values.batchMax,
    summaryExtra: {},
    evidenceExtra: {}, // Edge id -> fields laid over the evidence answer
    missing: new Set(), // Edge ids the server no longer has (404)
    // The ways of reaches (the argument `reach`, <dir>.<target>.<node>): the Edge ids of the way, nearest the
    // target first. A way not named here has no suggested Edge; a target or a Node of no row is 404.
    ways: {},
  };
}

export const apiError = (code, message = '') => Object.assign(new Error(message), { code, status: 0 });

// An Edge of the model wherever it is listed now, or undefined.
export const rowOf = (world, id) => [...world.queue, ...world.rejected, ...world.deferred, ...world.batched, ...(world.others || [])].find((item) => item.id === id);

export function summaryOf(world) {
  let place = 0;
  const lanes = world.lanes.map((item) => ({ ...item, place: item.remaining > 0 ? (place += 1) : null }));
  return like(SUMMARY, { result: like(SUMMARY.result, { total: world.queue.length, batchMax: world.batchMax,
    views: like(SUMMARY.result.views, { queue: world.queue.length, deferred: world.deferred.length, batched: world.batched.length, rejected: world.rejected.length }),
    canPrepare: true, prepareBlocked: null, validation: 'passed', lanes, ...world.summaryExtra }) });
}

export function pageOf(world, params) {
  let items = { queue: world.queue, rejected: world.rejected, deferred: world.deferred, batched: world.batched }[params.view] || [];
  if (params.view === 'batched') items = items.filter((row) => !world.missing.has(row.id)); // an Edge the model no longer has is in no batch's rows
  if (params.pair) items = items.filter((row) => `${row.from.layer}-${row.to.layer}` === params.pair);
  if (params.type) items = items.filter((row) => row.type === params.type);
  if (params.node) {
    if (![...world.queue, ...world.rejected].some((row) => row.from.id === params.node || row.to.id === params.node)) throw apiError('NOT_FOUND', 'no such Node');
    items = items.filter((row) => row.from.id === params.node || row.to.id === params.node);
  }
  if (params.reach) {
    const [, target, node] = params.reach.split('.');
    const known = new Set([...world.queue, ...world.rejected, ...world.deferred, ...world.batched, ...(world.others || [])].flatMap((row) => [row.from.id, row.to.id]));
    if (!known.has(target) || !known.has(node)) throw apiError('NOT_FOUND', `unknown node ${known.has(target) ? node : target}`);
    const way = world.ways[params.reach] || [];
    items = items.filter((row) => way.includes(row.id)).sort((a, b) => way.indexOf(a.id) - way.indexOf(b.id));
  }
  const lanes = [];
  for (const row of items) {
    const known = lanes.find((item) => item.id === row.lane);
    if (known) known.rows += 1; else lanes.push(like(QUEUE.result.lanes[0], { id: row.lane, rows: 1 }));
  }
  return like(QUEUE, { result: like(QUEUE.result, { kind: 'suggested_edges', view: params.view, items: items.slice(params.offset, params.offset + params.limit),
    total: items.length, limit: params.limit, offset: params.offset, lanes }) });
}

export function evidenceOf(world, id) {
  const row = rowOf(world, id);
  if (!row || world.missing.has(id)) throw apiError('NOT_FOUND', 'no such Edge');
  const { hubGain, hubRows, why, session, defer, ...edge } = row;
  const extra = world.evidenceExtra[id] || {};
  const said = EVIDENCE.result;
  return like(EVIDENCE, { result: like(said, {
    edge: like(said.edge, { ...edge, reason: `the whole reason of ${id}`, reasonTruncated: false, origin: 'ai',
      from: like(said.edge.from, { ...row.from, revision: 1, summary: `summary of ${row.from.key}`, content: { description: `content of ${row.from.key}` } }),
      to: like(said.edge.to, { ...row.to, revision: 2, summary: null, content: {} }), ...(extra.edge || {}) }),
    changeSet: 'changeSet' in extra ? extra.changeSet : like(said.changeSet, { id: 'chg_0001', appliedAt: '2026-11-09T12:09:17Z', createdAt: '2026-11-09T12:09:15Z', summary: 'b_001: modelled the returns', operationId: 'op_edge_005' }),
    sourceRefs: extra.sourceRefs || [],
    evidence: like(said.evidence, { ledger: true, fallback: false, batchId: null, sections: [], sectionTotal: 0, unresolved: [], error: null, ...(extra.evidence || {}) }) }),
  gui: like(EVIDENCE.gui, { cli: { history: `inspan log --entity edge --target ${id} --project /work/app`, ...('changeSet' in extra && !extra.changeSet ? {} : { changeSet: 'inspan trace chg_0001 --project /work/app' }) } }) });
}

// --- the work folder of the stand-in: batches and defers ------------------------------------------------
const CARD = sample('session', 'an open batch that needs an approval');
const SAVED = sample('defers', 'the defers were saved');
const SESSIONS = sample('sessions', 'sessions of every state, the ones that hold Edges first');
const AFTER = { confirm: 'confirmed', reject: 'rejected', reopen: 'suggested' };

// The error a refused request gives the page, as api.mjs builds it: `said` is the error object of the
// body ({code, message, ...}); a name is one of the contract's error samples.
export function refusal(said, status = 409) {
  const error = typeof said === 'string' ? errorSample(said) : { status, body: { error: said } };
  return Object.assign(new Error(error.body.error.message), { status: error.status, code: error.body.error.code, details: error.body.error });
}

// What the card of a batch says of each of its Edges now.
const currentOf = (world, edgeId) => {
  const row = world.missing.has(edgeId) ? null : rowOf(world, edgeId);
  return row ? { revision: row.revision, status: row.status } : null;
};
const cardNow = (world, card) => like(card, { decisions: card.decisions.map((row) => ({ ...row, current: currentOf(world, row.edgeId) })) });
const listItem = ({ approvalRequirement, decisions, ...item }) => item;
const place = (world, row) => (row.status === 'rejected' ? world.rejected : world.queue);
// The Edges a batch held go back to where their status puts them.
function release(world, sessionId) {
  for (const row of world.batched.filter((item) => item.session.id === sessionId)) {
    const { session, ...free } = row;
    place(world, free).push(free);
  }
  world.batched = world.batched.filter((item) => item.session.id !== sessionId);
}

// A note as the server stores it: without the white space around it (Python's str.strip(), which leaves
// U+FEFF where it is), and null for none.
const noteKept = (note) => (typeof note === 'string' ? note.replace(/^[^\S\ufeff]+|[^\S\ufeff]+$/g, '') || null : null);

// A card as the server would prepare it for `sent` (the body of POST /api/review/sessions), built on the
// contract's sample of an open batch. `extra`: fields laid over it (another approval case).
export function cardOf(world, sent, extra = {}) {
  const number = world.sessions.length + (world.prepared || 0) + 1;
  const id = `20261110T0130${String(number).padStart(2, '0')}Z-${String(number).padStart(8, '0')}`;
  const requestHash = `${String(number).padStart(8, 'b')}${'f'.repeat(56)}`;
  const folder = `/work/app/design/gui/${id}`;
  const counts = { confirm: 0, reject: 0, reopen: 0 };
  const decisions = sent.decisions.map((item, at) => {
    const row = rowOf(world, item.edgeId);
    counts[item.decision] += 1;
    const end = (part) => ({ id: part.id, key: part.key, title: part.title, layer: part.layer });
    return like(CARD.result.decisions[0], { edgeId: item.edgeId, operationId: `op_r${String(at + 1).padStart(3, '0')}`, decision: item.decision, revision: item.revision,
      note: noteKept(item.note), type: row.type, from: end(row.from), to: end(row.to), statusBefore: row.status, statusAfter: AFTER[item.decision],
      current: { revision: row.revision, status: row.status } });
  });
  return like(CARD.result, { id, folder, proposalId: `prop_guirev_${id}`, changeSetId: `chg_${String(number).padStart(32, '0')}`, requestHash, hash8: requestHash.slice(0, 8),
    counts, decisions, supersedes: sent.supersedes || null, supersededBy: null,
    commands: like(CARD.result.commands, { run: `inspan apply ${folder}/prepared.json --approve --project /work/app`,
      approve: `inspan approve ${folder}/prepared.json --out ${folder}/approval.json --by <name>`,
      apply: `inspan apply ${folder}/prepared.json --approval ${folder}/approval.json --project /work/app` }), ...extra });
}

// POST /api/review/sessions as the server does it: every Edge has to be free (or held by the batch that
// is replaced) and as the page saw it; the batch then holds its Edges, and the one it replaces lets go.
function prepared(world, sent) {
  const badNote = refusedNote(sent.decisions, 'decisions');
  if (badNote) throw badNote;
  const old = sent.supersedes ? world.sessions.find((item) => item.id === sent.supersedes) : null;
  if (sent.supersedes && !old) throw refusal({ code: 'NOT_FOUND', message: `unknown session ${sent.supersedes}` }, 404);
  if (old && !['open', 'needs_re_prepare'].includes(old.state)) throw refusal(like(errorSample('a session that is closed').body.error, { sessionId: old.id, state: old.state }));
  const blocked = [];
  for (const item of sent.decisions) {
    const row = world.missing.has(item.edgeId) ? null : rowOf(world, item.edgeId);
    if (!row) blocked.push({ edgeId: item.edgeId, reason: 'missing' });
    else if (row.revision !== item.revision) blocked.push({ edgeId: item.edgeId, reason: 'revision', revision: item.revision, currentRevision: row.revision });
    else if (row.session && !(old && row.session.id === old.id)) blocked.push({ edgeId: item.edgeId, reason: 'overlap', sessionId: row.session.id, sessionState: row.session.state });
  }
  if (blocked.length) throw refusal(like(errorSample('decisions that cannot be prepared').body.error, { message: `${blocked.length} of ${sent.decisions.length} decisions cannot be prepared; nothing was written`, blocked }));
  if (old) {
    release(world, old.id);
    Object.assign(old, { state: 'superseded', canPrepareAgain: false, canAbandon: false, notes: [] });
  }
  const card = cardOf(world, sent, world.cardExtra || {});
  if (old) old.supersededBy = card.id;
  for (const item of sent.decisions) {
    const row = rowOf(world, item.edgeId);
    for (const name of ['queue', 'rejected', 'deferred']) world[name] = world[name].filter((other) => other.id !== item.edgeId);
    const { defer, ...held } = row;
    world.batched.push({ ...held, session: { id: card.id, state: 'open', decision: item.decision } });
  }
  world.sessions.unshift(card);
  return like(CARD, { result: cardNow(world, card) });
}

// The work folder as it is after a batch was prepared from `sent`: the card of that batch (a test's
// way to start with batches in the folder).
export function prepareIn(world, sent) {
  const { id } = prepared(world, sent).result;
  return world.sessions.find((item) => item.id === id);
}

function abandoned(world, id) {
  const card = world.sessions.find((item) => item.id === id);
  if (!card) throw refusal({ code: 'NOT_FOUND', message: `unknown session ${id}` }, 404);
  if (!['open', 'needs_re_prepare'].includes(card.state)) throw refusal(like(errorSample('a session that is closed').body.error, { sessionId: id, state: card.state }));
  release(world, id);
  Object.assign(card, { state: 'abandoned', abandonedAt: '2026-11-10T02:00:00Z', canPrepareAgain: false, canAbandon: false, notes: [] });
  return like(CARD, { result: cardNow(world, card) });
}

// A note the server refuses (longer than the contract's `values.noteChars`): the place of the first such
// note in `list`, as the refusal names it, or null.
function refusedNote(items, list) {
  const { noteChars } = CONTRACT.values;
  const bad = (note) => typeof note === 'string' && [...note].length > noteChars;
  const index = items.findIndex((item) => bad(item.note));
  return index < 0 ? null : refusal(like(errorSample('a note that is refused').body.error, { at: { list, index, field: 'note' } }), 400);
}

// POST /api/review/defers as the server does it: one record for the whole request, or nothing. The
// answer says what is in force for each item, in the order sent. `world.defersFull`: the folder of the
// records holds as many as the server takes.
function deferred(world, sent) {
  if (world.defersFull) throw refusal('defers that cannot be saved because the folder holds too many records');
  const badNote = refusedNote(sent.items, 'items');
  if (badNote) throw badNote;
  const blocked = [];
  for (const item of sent.items) {
    const row = world.missing.has(item.edgeId) ? null : rowOf(world, item.edgeId);
    if (!row) blocked.push({ edgeId: item.edgeId, reason: 'missing' });
    else if (row.revision !== item.revision) blocked.push({ edgeId: item.edgeId, reason: 'revision', revision: item.revision, currentRevision: row.revision });
    else if (row.status !== 'suggested') blocked.push({ edgeId: item.edgeId, reason: 'status', action: item.action, currentStatus: row.status });
  }
  if (blocked.length) throw refusal(like(errorSample('defers that cannot be saved').body.error, { blocked }));
  const counts = { defer: 0, undefer: 0 };
  for (const item of sent.items) {
    const row = rowOf(world, item.edgeId);
    counts[item.action] += 1;
    if (row.session) continue; // a held Edge stays in its batch
    world.queue = world.queue.filter((other) => other.id !== item.edgeId);
    world.deferred = world.deferred.filter((other) => other.id !== item.edgeId);
    const { defer, ...free } = row;
    if (item.action === 'defer') world.deferred.push({ ...free, defer: { note: noteKept(item.note), recordedAt: SAVED.result.recordedAt } });
    else world.queue.push(free);
  }
  world.records = (world.records || 0) + 1;
  return like(SAVED, { result: like(SAVED.result, { ...counts, file: `20261110T0130${String(world.records).padStart(2, '0')}123456Z-9f8e7d6c.json`,
    inForce: sent.items.map((item) => ({ edgeId: item.edgeId, revision: item.revision, deferred: item.action === 'defer' })) }) });
}

function sessionsOf(world, params) {
  const holding = (item) => ['open', 'needs_re_prepare'].includes(item.state);
  const all = [...world.sessions.filter(holding), ...world.sessions.filter((item) => !holding(item))];
  const limit = params && params.limit !== undefined ? params.limit : CONTRACT.values.sessionPage;
  const offset = (params && params.offset) || 0;
  const states = Object.fromEntries(CONTRACT.values.sessionStates.map((state) => [state, all.filter((item) => item.state === state).length]));
  return like(SESSIONS, { result: like(SESSIONS.result, { items: all.slice(offset, offset + limit).map(listItem), total: all.length, limit, offset, states, ignored: world.ignored || 0 }) });
}

function sessionOf(world, id) {
  const card = world.sessions.find((item) => item.id === id);
  if (!card) throw refusal({ code: 'NOT_FOUND', message: `unknown session ${id}` }, 404);
  return like(CARD, { result: cardNow(world, card) });
}

// Every request waits until the test answers it: `flush()` answers all that wait from the model as it
// is at that moment; a test about late answers answers them one by one, in the order it wants.
// The server keeps to the contract and holds the page to it: a request the contract does not name (a
// path, a method, an argument, a body that is not of the contract's shape or over its limits), an
// answer that is not of the samples' shape, and a read of a field no sample has are `faults`, and a
// test with a fault fails (mount). A request that writes is answered as the server would: the stand-in's
// work folder (`sessions`, `batched`, `deferred`) changes with it.
export class Server {
  constructor(world) {
    this.world = world;
    this.calls = [];
    this.faults = [];
    this.request = (path, { params, signal = null, method = 'GET', body } = {}) => new Promise((resolve, reject) => {
      this.faults.push(...requestFaults(path, params, { method, body }));
      this.calls.push({ path, method, params: params ? { ...params } : null, body: body === undefined ? undefined : structuredClone(body), signal, resolve, reject, done: false });
    });
  }

  said(call) {
    if (this.world.said) return this.world.said(call); // a test that answers with the contract's samples as they stand
    const route = routeOf(call.path, call.method);
    const id = () => decodeURIComponent(call.path.split('/')[4]);
    if (route === 'summary') return summaryOf(this.world);
    if (route === 'find') return pageOf(this.world, call.params);
    if (route === 'sessions') return sessionsOf(this.world, call.params);
    if (route === 'session') return sessionOf(this.world, id());
    if (route === 'prepare') return prepared(this.world, call.body);
    if (route === 'abandon') return abandoned(this.world, id());
    if (route === 'defers') return deferred(this.world, call.body);
    return evidenceOf(this.world, decodeURIComponent(call.path.split('/').pop()));
  }

  async answer(call) {
    call.done = true;
    let said;
    try {
      said = this.said(call);
    } catch (error) {
      if (error.details) this.faults.push(...errorFaults(error.details).map((fault) => `the stand-in server's answer to ${call.path}: ${fault}`));
      call.reject(error);
      return settled();
    }
    const route = routeOf(call.path, call.method);
    this.faults.push(...answerFaults(route, said).map((fault) => `the stand-in server's answer to ${call.path}: ${fault}`));
    call.resolve(strict(route, said, (fault) => this.faults.push(fault)));
    return settled();
  }

  async fail(call, code) {
    call.done = true;
    call.reject(apiError(code, `${code} from the test`));
    await settled();
  }

  // The answer does not come. `carried` true: the server carried the request out and its answer was
  // lost on the way (the stand-in's work folder changes); false: the request never arrived. `how` is
  // what api.mjs makes of it: NETWORK, TIMEOUT, or a number for an answer with that status and no body
  // the page can read: something between the page and the server that answered in its place (a 5xx page
  // that is no answer of the server: no error object), or the server's own 200 cut off on the way.
  async lose(call, { carried = true, how = 'NETWORK' } = {}) {
    call.done = true;
    if (carried) this.said(call);
    call.reject(typeof how === 'number' ? Object.assign(new Error(`HTTP ${how}`), { code: 'INTERNAL_ERROR', status: how, details: null }) : apiError(how, `${how} from the test`));
    await settled();
  }

  // Refuses a call as the server would: `said` is the name of an error sample of the contract, or the
  // error object itself ({code, message, ...}) with its HTTP status.
  async refuse(call, said, status = 409) {
    call.done = true;
    const error = refusal(said, status);
    this.faults.push(...errorFaults(error.details).map((fault) => `the stand-in server's refusal of ${call.path}: ${fault}`));
    call.reject(error);
    await settled();
  }

  waiting(path = '') {
    return this.calls.filter((call) => !call.done && call.path.startsWith(path));
  }

  asked(path) {
    return this.calls.filter((call) => call.path.startsWith(path));
  }

  // The requests that write, in the order they were sent.
  posts() {
    return this.calls.filter((call) => call.method !== 'GET');
  }

  // `held`: calls the test answers itself, later.
  async flush(...held) {
    const due = () => this.waiting().filter((call) => !held.includes(call));
    await settled();
    for (let round = 0; round < 50 && due().length; round += 1) for (const call of due()) await this.answer(call);
  }
}

export function memory(initial = {}) {
  const data = new Map(Object.entries(initial));
  return { data, getItem: (key) => (data.has(key) ? data.get(key) : null), setItem: (key, value) => { data.set(key, String(value)); },
    removeItem: (key) => { data.delete(key); } };
}

// The storage of one browser as the windows of one address see it: each window has its own object over
// the same data, and a write in one is told to the others (the "storage" event), never to itself.
export function browserData(initial = {}) {
  const data = new Map(Object.entries(initial));
  const windows = [];
  const tell = (from, key, newValue) => { for (const other of windows) if (other !== from) for (const heard of other.listeners) heard({ key, newValue, storageArea: other }); };
  const open = () => {
    const own = { data, listeners: [], getItem: (key) => (data.has(key) ? data.get(key) : null),
      setItem: (key, value) => { data.set(key, String(value)); tell(own, key, String(value)); },
      removeItem: (key) => { data.delete(key); tell(own, key, null); } };
    windows.push(own);
    return own;
  };
  return { data, open };
}

export const refuses = () => { throw new Error('storage is blocked'); };
export const KEY = `${DRAFT_KEY}:/work/app`;
// The stored draft: `stored` is what it says of each decision ({edgeId, decision, revision, note}),
// `storedWhole` each entry as it is stored, with the names it keeps of its row ({from, to, lane}), and
// `storedReplaces` the batch the next one replaces, as stored.
export const storedWhole = (storage) => JSON.parse(storage.data.get(KEY) || '{"entries":[]}').entries;
export const stored = (storage) => storedWhole(storage).map(({ edgeId, decision, revision, note }) => ({ edgeId, decision, revision, note }));
export const storedReplaces = (storage) => JSON.parse(storage.data.get(KEY) || '{}').replaces || null;
// A stored draft: each entry as [edgeId, decision, revision, note, names] (names: {from, to, lane} of
// its row; an entry stored by an earlier page has none).
export const draftOf = (...entries) => ({ [KEY]: JSON.stringify({ version: 1,
  entries: entries.map(([edgeId, decision, revision = 1, note = '', names = {}]) => ({ edgeId, decision, revision, note, ...names })) }) });
// The names the page keeps of a row of the stand-in's model.
export const namesOf = (row) => ({ from: row.from.key, to: row.to.key, lane: row.lane });

// The screen with its stand-ins; nothing is asked before the test calls show() or openRoute().
export const PROJECT = { projectRoot: '/work/app', layerNames: { L1: 'Business', L2: 'Requirements' } };
export const EDIT = { ...PROJECT, edit: true }; // the project facts of a server with the review writes (inspan gui without --read-only)
export function mount(t, { world = model(), storage = memory(), hash = '#review', project = PROJECT, copier = undefined } = {}) {
  const dom = installDom();
  t.after(dom.remove);
  const server = new Server(world);
  t.after(() => assert.deepEqual(server.faults, [], 'the page and its stand-in server keep to review-contract.json'));
  const page = { open: true, narrow: false, project, toasts: [], failures: [], opened: [], addresses: [] };
  const nav = { hash, pushed: [], replaced: [], read: () => nav.hash, port: () => '8871',
    push: (next) => { if (nav.hash !== next) { nav.pushed.push(next); nav.hash = next; } }, replace: (next) => { nav.replaced.push(next); nav.hash = next; } };
  const timers = { waiting: [], set: (fn, ms) => { const entry = { fn, ms }; timers.waiting.push(entry); return entry; },
    clear: (entry) => { timers.waiting = timers.waiting.filter((item) => item !== entry); },
    run: () => { for (const entry of timers.waiting.splice(0)) entry.fn(); } };
  const root = dom.el('main');
  const tab = dom.el('button');
  const screen = new ReviewScreen(root, { tab, project: () => page.project, isOpen: () => page.open, openNode: (id) => page.opened.push(id),
    openAddress: (hash) => page.addresses.push(hash), toast: (text, tone) => page.toasts.push([text, tone]), onFailure: (error) => page.failures.push(error.code), request: server.request, storage, nav, timers,
    storageEvents: (heard) => { if (storage && storage.listeners) storage.listeners.push(heard); }, narrow: () => page.narrow, copier });
  const rows = () => root.querySelectorAll('li.rv-row');
  const row = (id) => rows().find((item) => item.dataset.edge === id);
  const toggle = (id, decision) => row(id).querySelector(`button.rv-d-${decision}`);
  const pressed = (id) => row(id).querySelectorAll('.rv-decide button').filter((button) => button.getAttribute('aria-pressed') === 'true').map((button) => button.dataset.decision);
  // the evidence of the selected row, once the cursor has rested on it
  const rest = async () => { timers.run(); await server.flush(); };
  return { dom, world, server, page, nav, timers, storage, root, tab, screen, rows, row, toggle, pressed, rest,
    ids: () => rows().map((item) => item.dataset.edge), text: (selector) => root.querySelector(selector).textContent };
}

// Whether `el` has the keyboard once the browser has drawn its next frame: the focus of an element that
// was hidden or switched off goes to the page body then, not before (fake-dom.mjs flushFocus). Every
// check of the keyboard's place lets that frame pass first, so a rule that only looks right until the
// frame fails here as it fails in a browser.
// (assert.equal on two elements prints both when it fails, and the page with them.)
export const focusOn = (el) => {
  flushFocus();
  return globalThis.document.activeElement === el;
};
// The element that has the keyboard after that frame.
export const focused = () => {
  flushFocus();
  return globalThis.document.activeElement;
};

// What a screen reader says of an element: its text without the parts that are hidden from it.
// What a row shows: its text without what is there for a screen reader alone.
export const seen = (node) => (node.childNodes ? node.childNodes.filter((child) => child.className !== 'sr-only').map(seen).join('') : node.textContent);
export const spoken = (node) => (node.childNodes ? node.childNodes.filter((child) => !(child.getAttribute && child.getAttribute('aria-hidden') === 'true')).map(spoken).join('') : node.textContent);

export async function opened(t, options) {
  const ui = mount(t, options);
  ui.screen.show();
  await ui.server.flush();
  return ui;
}

// --- what the tests of the write side read off the screen ---------------------------------------------
export const trayOf = (ui) => ({ prepare: ui.root.querySelector('button.rv-prepare'), save: ui.root.querySelector('button.rv-savedefers'),
  why: ui.root.querySelector('#rv-prepare-why'), defersWhy: ui.root.querySelector('#rv-defers-why'), refused: ui.root.querySelector('.rv-tray .rv-refused'),
  replace: ui.root.querySelector('.rv-tray .rv-replace'), held: ui.root.querySelector('.rv-tray .rv-heldbox'), check: ui.root.querySelector('.rv-tray .rv-tocheckbox'),
  gone: ui.root.querySelector('.rv-tray .rv-gone'), sent: ui.root.querySelector('.rv-tray .rv-changed'), skipped: ui.root.querySelector('.rv-tray .rv-skipped'),
  note: ui.root.querySelector('#rv-note'), noteSaid: ui.root.querySelector('#rv-note-said'), unfold: ui.root.querySelector('.rv-tray .rv-unfold') });
// The lines of a list of the tray, by the Edge each names.
export const linesOf = (box) => box.querySelectorAll('.rv-traylines li');
// The buttons of a part of the page that are on screen (a hidden one is there, and is not shown).
export const shownButtons = (box) => box.querySelectorAll('button').filter((button) => !button.closest('[hidden]'));
export const entriesOf = (ui) => Object.fromEntries(ui.root.querySelectorAll('button.rv-entry').map((button) => [button.dataset.list, button]));
export const countOf = (ui, name) => entriesOf(ui)[name].querySelector('.rv-entrycount').textContent;
export const gets = (ui, path) => ui.server.asked(path).filter((call) => call.method === 'GET');
export const kinds = (storage) => stored(storage).map((item) => [item.edgeId, item.decision]);
export const cardOn = (ui) => ui.root.querySelector('.rv-card .rv-cardbody');
// A press on a button whose request the test answers itself: the press is done when the answer is.
export async function press(ui, button) {
  const done = button.click();
  await settled();
  return done;
}
