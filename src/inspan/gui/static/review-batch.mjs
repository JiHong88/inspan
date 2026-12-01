// The write side of the Review tab, as far as a page has one: what [Prepare batch] and [Save defers]
// send, when each can be pressed, what a refusal says, what [Prepare again] takes back from a batch,
// and the drawing of a batch (its card, its line in the list of batches). The screen (review.mjs) hands
// these its draft and the server's answers. Nothing here asks the server anything, and nothing here or
// in the screen approves or applies: a batch is approved and applied in a terminal (`inspan approve`,
// `inspan apply`), and the card only shows the two lines to copy.
import { copyText, h, layerTextVar, layerVar, localTime } from './dom.mjs';
import { S } from './i18n.mjs';

export const BATCH_DECISIONS = ['confirm', 'reject', 'reopen']; // what one batch can hold; a defer is never one of them
export const DEFER_ACTIONS = ['defer', 'undefer']; // what [Save defers] records
export const DEFER_MAX = 1000; // items of one defers request: the most the server takes
export const SESSION_STATES = ['open', 'needs_re_prepare', 'applied', 'abandoned', 'superseded'];
export const HOLDING_STATES = ['open', 'needs_re_prepare']; // a batch in one of these keeps its Edges out of the queue
export const BLOCKED_REASONS = ['missing', 'duplicate', 'revision', 'status', 'overlap', 'cycle'];
export const SESSION_NOTES = ['precondition_conflict', 'no_approval_required'];
export const SESSION_PAGE = 50; // batches of one page of their list: the most the server gives
export const SESSION_ID = /^[A-Za-z0-9_-]{3,57}$/;
export const LOST_SESSIONS = 3; // cards read to find the batch of a request whose answer did not come
// What a note may hold, as the server has it (review-contract.json `values.noteChars`; a test holds it
// against that file): at most NOTE_CHARS characters. Half of a surrogate pair alone is no character: the
// server cannot store it.
export const NOTE_CHARS = 490;
const refusedCode = (code) => code >= 0xd800 && code <= 0xdfff;

// A note as the server takes it, and what was taken from the text to get there: {text, removed (characters
// a note cannot hold), cut (characters beyond NOTE_CHARS)}. Characters are counted as code points, as the
// schema that carries the note counts them. The server cuts and drops nothing itself: it refuses.
export function noteFit(value) {
  const chars = typeof value === 'string' ? Array.from(value) : [];
  const kept = chars.filter((char) => !refusedCode(char.codePointAt(0)));
  const fits = kept.length > NOTE_CHARS ? kept.slice(0, NOTE_CHARS) : kept;
  return { text: fits.join(''), removed: chars.length - kept.length, cut: kept.length - fits.length };
}

// The same for text that was put into a field: `caret` is where the field's caret stands, behind what
// was put in (UTF-16 units from the start, as a field counts them). What does not fit is taken out
// there, so typing or pasting in the middle of a full note never cuts what the note held; with the
// caret at the end this is noteFit. `caret` of the answer is where the caret stands in the fitted text.
export function noteFitAt(value, caret) {
  const text = typeof value === 'string' ? value : '';
  const at = Number.isInteger(caret) && caret >= 0 && caret < text.length ? caret : text.length;
  const parts = [text.slice(0, at), text.slice(at)].map((part) => Array.from(part));
  const [head, tail] = parts.map((chars) => chars.filter((char) => !refusedCode(char.codePointAt(0))));
  const cut = Math.max(0, head.length + tail.length - NOTE_CHARS);
  const here = Math.min(cut, head.length); // (the rest, when less than that stands before the caret, goes off the end)
  const kept = [head.slice(0, head.length - here).join(''), tail.slice(0, tail.length - (cut - here)).join('')];
  return { text: kept.join(''), removed: parts[0].length + parts[1].length - head.length - tail.length, cut, caret: kept[0].length };
}

// A note as it is sent: the text as written, or null when it says nothing.
const noteSent = (note) => (typeof note === 'string' && note.trim() ? note : null);

// The same note as a card gives it back: the server stores a note without the white space around it
// (its own white space, which U+FEFF is not: trim() would take that too), and null for none.
export const noteStored = (note) => (noteSent(note) === null ? null : note.replace(/^[^\S\ufeff]+|[^\S\ufeff]+$/g, '') || null);

// Whether a draft entry is still what was sent of its Edge: the same decision, on the same revision, with
// the same note. `now` is the entry the draft holds when the answer is here (undefined: it was taken back).
export const sameSent = (now, sent) => Boolean(now) && now.decision === sent.decision && now.revision === sent.revision && noteSent(now.note) === noteSent(sent.note);

// The entries of a request whose draft entry is no longer what was sent when the answer came (another
// window changed it meanwhile): [{edgeId, from?, to?, lane?, sent: {decision, note}, last: {decision, note} | null}].
export function changedAfter(sent, draft) {
  return sent.filter((entry) => !sameSent(draft.get(entry.edgeId), entry)).map((entry) => {
    const now = draft.get(entry.edgeId);
    const { edgeId, from, to, lane } = entry;
    return { edgeId, ...(from && to ? { from, to } : {}), ...(lane ? { lane } : {}), sent: { decision: entry.decision, note: noteSent(entry.note) },
      last: now ? { decision: now.decision, note: noteSent(now.note) } : null };
  });
}

// The decisions of the draft that still stand (their Edge is still in the list they were made in),
// split by where they go: into a batch (confirm, reject, reopen) or into the defers record (defer,
// undefer). `batchChanged` and `defersChanged` count those marked "check again" in each part.
// `checks` says how each stands, by `get(edgeId)`: 'ok', 'changed', 'gone', or 'held' (a batch other than
// the one being replaced holds the Edge: such a decision is not sent either). `apart` counts the
// decisions that are not sent.
export function draftParts(draft, checks) {
  const parts = { batch: [], defers: [], batchChanged: 0, defersChanged: 0, apart: 0 };
  for (const entry of draft.values()) {
    const state = checks.get(entry.edgeId);
    if (state === 'gone' || state === 'held') {
      parts.apart += 1;
      continue;
    }
    const batch = BATCH_DECISIONS.includes(entry.decision);
    (batch ? parts.batch : parts.defers).push(entry);
    if (state === 'changed') parts[batch ? 'batchChanged' : 'defersChanged'] += 1;
  }
  return parts;
}

// The body of POST /api/review/sessions: each decision with the revision the viewer saw and its note.
// `supersedes` (a session id) is only there after [Prepare again].
export function prepareBody(entries, supersedes = null) {
  const body = { decisions: entries.map((entry) => ({ edgeId: entry.edgeId, decision: entry.decision, revision: entry.revision, note: noteSent(entry.note) })) };
  if (supersedes) body.supersedes = supersedes;
  return body;
}

// The body of one POST /api/review/defers: defers and undefers of the draft, at most DEFER_MAX of them.
export function defersBody(entries) {
  return { items: entries.map((entry) => ({ edgeId: entry.edgeId, revision: entry.revision, action: entry.decision, note: noteSent(entry.note) })) };
}

// What one press of [Save defers] sends: the draft's defers and undefers in the order of the draft, in
// requests of at most `most` items, one after the other.
export function deferChunks(entries, most = DEFER_MAX) {
  const chunks = [];
  for (let at = 0; at < entries.length; at += most) chunks.push(entries.slice(at, at + most));
  return chunks;
}

// Whether [Prepare batch] can be pressed, and the words beside it. `off`: the button is switched off.
// `busy`: one of the tab's requests is on its way; the button stays and a press does nothing. While its
// own request is on its way the button is never switched off, whatever the draft holds by then: it has
// the keyboard. While another request is, a button that has nothing to send stays off as it was.
// `edit` is the server's `gui.edit` as it came (false with --read-only, absent on a server that knows no
// such mode), `summary` the result of /api/review/summary or null, `parts` draftParts(), `posting` the
// request on its way or null.
export function prepareState({ edit, summary, parts, posting }, strings = S) {
  const R = strings.review;
  const W = R.prepareWhy;
  if (edit !== true) return { off: true, busy: false, why: edit === false ? R.prepareEditOff : R.prepareUnavailable };
  if (posting === 'prepare') return { off: false, busy: true, why: W.sending };
  const off = (why) => ({ off: true, busy: false, why });
  if (!summary) return off(W.summary);
  if (summary.canPrepare === false) return off(W.blocked);
  const count = parts.batch.length;
  if (!count) return off(parts.defers.length ? W.defersOnly : parts.apart ? W.apart : W.none);
  if (Number.isInteger(summary.batchMax) && count > summary.batchMax) return off(W.over(summary.batchMax));
  if (parts.batchChanged) return off(W.check(parts.batchChanged));
  return posting ? { off: false, busy: true, why: W.busy } : { off: false, busy: false, why: W.ready(count) };
}

// The same for [Save defers]; `count` is what it would send. More than one request can take holds no
// press back: the hint says in how many requests they go. On a server started with --read-only the button
// says itself that the defers stay in the draft, when there are any.
export function defersState({ edit, parts, posting }, strings = S) {
  const W = strings.review.defersWhy;
  const count = parts.defers.length;
  if (edit !== true) return { off: true, busy: false, count, why: edit === false && count ? W.editOff : '' };
  if (posting === 'defers') return { off: false, busy: true, count, why: W.sending };
  if (!count) return { off: true, busy: false, count, why: '' };
  if (parts.defersChanged) return { off: true, busy: false, count, why: W.check(parts.defersChanged) };
  if (posting) return { off: false, busy: true, count, why: '' };
  const requests = deferChunks(parts.defers).length;
  return { off: false, busy: false, count, why: requests > 1 ? W.several(count, requests) : W.ready(count) };
}

// --- a request whose answer did not come ------------------------------------------------------------------

// No answer of the server came: the request did not get through, took too long, something between the
// page and the server answered in its place (a 5xx without the server's error object), or the answer
// began as a success and its body could not be read (a 2xx that was cut off, or is no JSON: api.mjs makes
// an error without details of it). The request may or may not have been carried out.
export const lostAnswer = (error) => Boolean(error) && !error.details
  && (error.code === 'NETWORK' || error.code === 'TIMEOUT' || error.status >= 500 || (error.status >= 200 && error.status < 300));

// The batches of a page of the list that could be the one a lost [Prepare batch] made: open, replacing
// what was to be replaced, with the counts of what was sent. Their cards tell (holdsSent).
export function lostCandidates(items, sent, supersedes = null) {
  const counts = { confirm: 0, reject: 0, reopen: 0 };
  for (const entry of sent) counts[entry.decision] += 1;
  return items.filter((item) => item.state === 'open' && (item.supersedes || null) === (supersedes || null)
    && BATCH_DECISIONS.every((decision) => item.counts[decision] === counts[decision])).slice(0, LOST_SESSIONS);
}

// Whether a batch (its card) is open and holds exactly the Edges that were sent, with the decisions and
// the notes that were sent: only such a batch is the one a request made. `notes` false leaves the notes
// out: a batch that holds the same decisions with other notes was prepared by somebody else.
export function holdsSent(card, sent, { notes = true } = {}) {
  if (!card || card.state !== 'open' || card.decisions.length !== sent.length) return false;
  const rows = new Map(card.decisions.map((row) => [row.edgeId, row]));
  return sent.every((entry) => {
    const row = rows.get(entry.edgeId);
    return Boolean(row) && row.decision === entry.decision && row.revision === entry.revision && (!notes || (row.note ?? null) === noteStored(entry.note));
  });
}

// What is in force now for the items of a lost [Save defers], against `deferred` (a Map: the Edges the
// deferred list holds now, each with the note of its record, null for none) and `read(entry)` (whether
// the part of that list the entry would be in was read whole): `done` are in force as sent, `kept` are
// not, `unknown` could not be told, and `other` are deferred with another note than the one that was
// sent: somebody else recorded that, so the item is not the one this press asked for and its note is
// nowhere but in the draft.
export function lostDefers(sent, deferred, read = () => true) {
  const parts = { done: [], kept: [], unknown: [], other: [] };
  for (const entry of sent) {
    const there = deferred.has(entry.edgeId);
    const wanted = entry.decision === 'defer';
    const told = there || read(entry); // an Edge that is not listed is only known to be out when its part was read whole
    if (!told) parts.unknown.push(entry);
    else if (there !== wanted) parts.kept.push(entry);
    else if (wanted && (deferred.get(entry.edgeId) ?? null) !== noteStored(entry.note)) parts.other.push(entry);
    else parts.done.push(entry);
  }
  return parts;
}

// What the server said when it refused a POST (`kind`: 'prepare', 'defers' or 'abandon'), with the
// fields its code carries: {kind, code, status, message, blocked: Map(edgeId -> [item]) in the server's order,
// cycle (the model's own confirmed cycle, or null), stale, sessionId, state, folder, written, files, limit,
// at (the place of a refused note: {list, index, field}, or null), sent (the Edge ids of the request,
// in the order they were sent), noteOf (the Edge whose note was refused, or null), recorded (the items
// that requests of the same press recorded before this one)}. The screen sets two codes of its own for a
// request whose answer did not come: 'LOST' (the work folder was read again and does not show what
// was sent) and 'UNREACHABLE' (it could not be read again); `words` is a sentence the screen made itself.
// A [Prepare again] that changed nothing is said in the same place (kind 'again', code 'REPLACING', with
// `sessionId` and `hash8` of the batch that is being replaced and `changed`, the decisions of it changed here).
// `other` ({id, hash8}) is a batch the second reading found that holds what was sent with other notes.
export function refusalOf(kind, error, sent = []) {
  const said = error && error.details && typeof error.details === 'object' ? error.details : {};
  const list = (value) => (Array.isArray(value) ? value : []);
  const count = (value) => (Number.isInteger(value) ? value : null);
  const blocked = new Map();
  for (const item of list(said.blocked)) {
    if (!item || typeof item.edgeId !== 'string') continue;
    blocked.set(item.edgeId, [...(blocked.get(item.edgeId) || []), item]);
  }
  const place = said.at && typeof said.at === 'object' ? said.at : null;
  const at = place && place.list === (kind === 'defers' ? 'items' : 'decisions') && count(place.index) !== null && place.field === 'note'
    ? { list: place.list, index: place.index, field: place.field } : null;
  return { kind, code: (error && error.code) || 'ERROR', status: (error && error.status) || 0, message: (error && error.message) || '', blocked,
    cycle: cycleOf(said.cycle),
    stale: list(said.staleRevisions).filter((item) => item && typeof item.targetId === 'string'),
    sessionId: typeof said.sessionId === 'string' ? said.sessionId : null, state: typeof said.state === 'string' ? said.state : null,
    folder: typeof said.folder === 'string' ? said.folder : null, written: list(said.written), files: count(said.files), limit: count(said.limit),
    at, sent: [...sent], noteOf: at && typeof sent[at.index] === 'string' ? sent[at.index] : null, recorded: 0 };
}

// A cycle as an answer names it: its Nodes by ID and by key, its Edges, and the confirmations other
// batches wait with on it (`waiting`, of a blocked item only).
function cycleOf(said) {
  if (!said || typeof said !== 'object') return null;
  const list = (value) => (Array.isArray(value) ? value : []);
  return { nodeIds: list(said.nodeIds), nodeKeys: list(said.nodeKeys), edgeIds: list(said.edgeIds),
    waiting: list(said.waiting).filter((item) => item && typeof item.edgeId === 'string' && typeof item.sessionId === 'string') };
}

// The reason of a refusal that names no Edge, in words of the UI language. A code this build has no
// sentence for gets the page's general message for it, or "the server answered with an error".
export function refusalWords(refused, strings = S, fallback = (code, other) => other) {
  const F = strings.review.refused;
  const C = F.code;
  const state = strings.review.batch.states[refused.state] || refused.state || '';
  if (refused.code === 'REVIEW_BLOCKED') return refused.cycle ? F.wholeCycle : F.blocked[refused.kind === 'defers' ? 'defers' : 'prepare'](refused.blocked.size);
  if (refused.code === 'SESSION_CLOSED') return refused.kind === 'abandon' ? C.ABANDON_CLOSED(state) : C.SESSION_CLOSED(state);
  if (refused.code === 'NOT_FOUND' && refused.kind === 'prepare') return C.SESSION_GONE;
  if (refused.code === 'INVALID_INPUT' && refused.at) return C.NOTE_REFUSED;
  if (refused.code === 'WORK_WRITE_FAILED') return C.WORK_WRITE_FAILED(refused.written.length);
  if (refused.code === 'DEFERS_FULL') return C.DEFERS_FULL(refused.files ?? 0, refused.limit ?? 0);
  if (refused.code === 'LOST' && refused.other) return F.lost.otherNotes(refused.other.hash8);
  if (refused.code === 'LOST') return refused.kind === 'abandon' ? F.lost.abandon(state) : F.lost[refused.kind];
  if (refused.code === 'UNREACHABLE') return refused.kind === 'abandon' ? F.lost.unreachableAbandon : F.lost.unreachable;
  if (refused.code === 'REPLACING') return C.REPLACING(refused.hash8 || refused.sessionId || '', refused.changed ?? 0);
  return typeof C[refused.code] === 'string' ? C[refused.code] : fallback(refused.code, C.other);
}

// What a refusal tells about the Edges it names, for the screen's own check of the draft:
// `absent` (Edges the model no longer has), `seen` (Map(edgeId -> {revision?, status?}): another revision
// or another status than the decision was made on), `unknown` (Edges that changed in a way the
// server could not tell: the screen reads them again), `held` (Map(edgeId -> {id, state, decision: null}):
// the batch that holds the Edge) and `sessions` (every batch the refusal names).
export function refusalFacts(refusal) {
  const absent = new Set();
  const seen = new Map();
  const unknown = new Set();
  const held = new Map();
  const sessions = new Set(refusal.sessionId ? [refusal.sessionId] : []);
  const note = (edgeId, fields) => seen.set(edgeId, { ...(seen.get(edgeId) || {}), ...fields });
  for (const [edgeId, items] of refusal.blocked) {
    for (const item of items) {
      if (item.reason === 'overlap' && typeof item.sessionId === 'string') {
        held.set(edgeId, { id: item.sessionId, state: item.sessionState, decision: null });
        sessions.add(item.sessionId);
      }
      for (const wait of (cycleOf(item.cycle) || { waiting: [] }).waiting) sessions.add(wait.sessionId);
      if (item.reason === 'missing') absent.add(edgeId);
      if (item.reason === 'revision' && Number.isInteger(item.currentRevision)) note(edgeId, { revision: item.currentRevision });
      if (item.reason === 'status' && typeof item.currentStatus === 'string') note(edgeId, { status: item.currentStatus });
    }
  }
  for (const item of refusal.stale) {
    if (Number.isInteger(item.currentRevision)) note(item.targetId, { revision: item.currentRevision });
    else unknown.add(item.targetId);
  }
  return { absent, seen, unknown, held, sessions };
}

// A cycle by its Nodes, as a person reads them: their keys in the order of the way (the IDs where the
// answer has no keys), then the Edges of it.
export function cycleWay(cycle, strings = S, { edges = cycle.edgeIds } = {}) {
  const keyed = cycle.nodeKeys.length === cycle.nodeIds.length && cycle.nodeKeys.length > 0;
  const nodes = (keyed ? cycle.nodeKeys : cycle.nodeIds).map((name, at) => [at ? ' → ' : '', keyed ? h('span', { class: 'key' }, String(name)) : h('code', null, String(name))]);
  return h('span', { class: 'rv-cycleids' }, ' ', nodes,
    edges.length ? [nodes.length ? ' · ' : '', strings.review.refused.cycleEdges, edges.map((id) => [' ', h('code', null, String(id))])] : null);
}

// One blocked item in words, as children for h(): the reason and what it carries (the revision the
// model has now, the status, the batch that holds the Edge, the way back of a cycle by its Nodes and
// the batches that wait with a confirmation on that way). A reason this build has no words for is shown
// as it came. `openBatch(id)` opens a batch's card; `tabindex` is what its link gets (a line of the tray
// keeps its controls out of the Tab order but for one line).
export function blockedWords(item, { strings = S, openBatch = null, tabindex = null } = {}) {
  const R = strings.review;
  const W = R.refused.reason;
  const batch = (sessionId) => {
    const id = h('code', null, sessionId);
    return openBatch ? h('button', { type: 'button', class: 'link rv-batchlink', ...(tabindex === null ? {} : { tabindex }), title: R.batch.open,
      onclick: () => openBatch(sessionId) }, id) : id;
  };
  if (item.reason === 'missing') return [W.missing];
  if (item.reason === 'duplicate') return [W.duplicate];
  if (item.reason === 'revision') return [W.revision(item.revision, item.currentRevision)];
  if (item.reason === 'status') {
    const wanted = item.decision || item.action || '';
    return [W.status(R.decision[wanted] || wanted, item.currentStatus)];
  }
  if (item.reason === 'overlap') return [W.overlap(R.batch.states[item.sessionState] || item.sessionState), ' ', batch(item.sessionId)];
  if (item.reason === 'cycle') {
    const cycle = cycleOf(item.cycle) || { nodeIds: [], nodeKeys: [], edgeIds: [], waiting: [] };
    return [W.cycle, cycleWay(cycle, strings, { edges: cycle.edgeIds.slice(1) }),
      cycle.waiting.map((wait) => h('span', { class: 'rv-waiting', dataset: { edge: wait.edgeId, session: wait.sessionId } }, ' · ', h('code', null, wait.edgeId), ' ',
        W.waiting(R.batch.states[wait.sessionState] || wait.sessionState), ' ', batch(wait.sessionId), '.')),
      ...(cycle.waiting.length ? [' ', W.waitingDo] : [])];
  }
  return [String(item.reason)];
}

// What [Prepare again] does with the decisions of a batch (the card of GET /api/review/sessions/{id}):
// `kept` go back into the tray as they were, because their Edge still has the revision the batch saw;
// `again` are left out and have to be decided again ('changed': another revision; 'gone': the Edge is
// not in the model). The server fills in no new revision, and neither does the page: the decision was
// made on what the Edge said before it changed.
// Each carries the names a draft entry keeps of its row: the two Node keys and the lane.
export function restoreParts(card) {
  const kept = [];
  const again = [];
  for (const row of card.decisions || []) {
    const now = row.current;
    const names = { from: row.from.key, to: row.to.key, lane: `${row.from.layer}-${row.to.layer}-${row.type}` };
    if (now && now.revision === row.revision) kept.push({ edgeId: row.edgeId, decision: row.decision, revision: row.revision, note: noteFit(row.note || '').text, ...names });
    else again.push({ edgeId: row.edgeId, decision: row.decision, why: now ? 'changed' : 'gone', revision: row.revision, currentRevision: now ? now.revision : null, ...names });
  }
  return { kept, again };
}

// --- copying a command ----------------------------------------------------------------------------------

// Selects what `el` shows, so that the browser's own copy key copies it.
export function selectContents(el) {
  try {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    selection.removeAllRanges();
    selection.addRange(range);
    return true;
  } catch {
    return false;
  }
}

// Copies `text` (a press is all the clipboard asks for at this address). Where the browser gives no
// clipboard, the text is selected in its box `el` instead. 'copied', 'selected', or 'failed'.
export async function copyOrSelect(el, text, { write = copyText, select = selectContents } = {}) {
  if (await write(text)) return 'copied';
  return select(el) ? 'selected' : 'failed';
}

// --- drawing ----------------------------------------------------------------------------------------------

// The state of a batch as a badge. What the state means is its tooltip and, for a screen reader, the
// words after its name (`stateTitle`).
export function stateBadge(state, strings = S) {
  const B = strings.review.batch;
  const means = B.stateTitle[state] || '';
  return h('span', { class: `badge plain rv-state rv-state-${SESSION_STATES.includes(state) ? state : 'other'}`, dataset: { state }, ...(means ? { title: means } : {}) },
    B.states[state] || state, means ? h('span', { class: 'sr-only' }, `: ${means}`) : null);
}

function layerPill(layer) {
  return h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, layer);
}

const endCell = (node) => [layerPill(node.layer), ' ', h('span', { class: 'key' }, node.key), ' ', h('span', { class: 'rv-ntitle' }, node.title)];

// The request hash with its first eight characters set apart: they are what the person types in the terminal.
export function hashParts(card) {
  const { requestHash, hash8 } = card;
  if (typeof requestHash !== 'string' || !requestHash.startsWith(hash8)) return [h('code', { class: 'rv-hash8' }, hash8)];
  return [h('code', { class: 'rv-hash8' }, hash8), h('code', { class: 'rv-hashrest' }, requestHash.slice(hash8.length))];
}

// One batch in the list of batches: its state, when it was prepared, its hash8 and what it decides.
export function sessionItem(item, { strings = S, onOpen }) {
  const B = strings.review.batch;
  return h('li', null, h('button', { type: 'button', class: 'rv-session', tabindex: '-1', dataset: { session: item.id }, title: B.open,
    onclick: () => onOpen(item.id) },
  stateBadge(item.state, strings), h('span', { class: 'rv-sesstime' }, localTime(item.createdAt)), h('code', { class: 'rv-hash8' }, item.hash8),
  h('span', { class: 'rv-sesscounts' }, B.counts(item.counts.confirm, item.counts.reject, item.counts.reopen)),
  h('span', { class: 'sub rv-sessapproval' }, item.approvalRequired ? B.required : B.notRequired)));
}

// A command as text in which the approver's placeholder is marked. The text of the box stays the
// command, character for character.
function commandText(text, placeholder) {
  const at = placeholder ? text.indexOf(`--by ${placeholder}`) : -1;
  if (at < 0) return [text];
  const start = at + '--by '.length;
  return [text.slice(0, start), h('mark', { class: 'rv-placeholder' }, placeholder), text.slice(start + placeholder.length)];
}

function commandLine(label, text, { placeholder = '', onCopy, strings }) {
  const box = h('code', { class: 'rv-cmdtext' }, commandText(text, placeholder));
  const said = h('span', { class: 'sub rv-cmdsaid', role: 'status' });
  return h('div', { class: 'rv-cmd' },
    h('div', { class: 'rv-cmdhead' }, h('span', { class: 'rv-cmdlabel' }, label),
      h('button', { type: 'button', class: 'small rv-copy', onclick: () => onCopy(box, text, said) }, strings.review.batch.copy), said),
    h('pre', { class: 'rv-cmdbox' }, box));
}

// The lines to copy, the server's text. First the one line (`run`): with an approval required it is
// `inspan apply … --approve`, which asks the name and "yes <hash8>" in the terminal and then applies;
// without, the plain apply line. The same work in two steps (approve, then apply: for an AI host that
// applies with the approval file the person made) waits in a closed <details>.
// Only an open batch has them (sessionCard): the lines of a batch that is closed are offered nowhere.
function commandsBlock(card, { onCopy, strings }) {
  const B = strings.review.batch;
  const { run, approve, apply, approverPlaceholder } = card.commands;
  const quoted = [run, approve, apply].some((line) => typeof line === 'string' && line.includes("'"));
  return h('section', { class: 'rv-cmds', 'aria-label': B.commands },
    h('h4', null, B.commands),
    commandLine(approve ? B.run : B.applyOnly, run, { onCopy, strings }),
    approve ? h('p', { class: 'note rv-runnote' }, B.runNote(card.hash8)) : null,
    approve ? h('details', { class: 'rv-steps' }, h('summary', null, B.steps),
      h('p', { class: 'note rv-stepsnote' }, B.stepsNote),
      commandLine(B.approve, approve, { placeholder: approverPlaceholder, onCopy, strings }),
      h('p', { class: 'note rv-placenote' }, B.placeholder(approverPlaceholder, card.hash8)),
      commandLine(B.apply, apply, { onCopy, strings })) : null,
    quoted ? h('p', { class: 'note rv-quotes' }, B.quotes) : null);
}

// The approval requirement as prepared.json has it: whether one is required, the effective mode, the
// mode of each layer the batch touches, and every rule that requires the approval with the fields it came with.
// A list a rule names (IDs of Nodes, of operations) stands in its line up to RULE_ITEMS items; a longer
// one is its name with the count, and the items wait in a closed <details>: three hundred IDs must not
// push the lines to copy screens down.
export const RULE_ITEMS = 5;
function approvalBlock(card, strings) {
  const B = strings.review.batch;
  const need = card.approvalRequirement && typeof card.approvalRequirement === 'object' ? card.approvalRequirement : {};
  const modes = need.layerModes && typeof need.layerModes === 'object' ? Object.entries(need.layerModes) : [];
  const rules = Array.isArray(need.requiredBy) ? need.requiredBy.filter((rule) => rule && typeof rule === 'object') : [];
  const items = (value) => value.map((id, at) => [at ? ', ' : '', h('code', null, String(id))]);
  const more = (rule) => Object.entries(rule).filter(([key, value]) => !['rule', 'reason', 'message'].includes(key) && Array.isArray(value) && value.length)
    .map(([key, value]) => (value.length > RULE_ITEMS
      ? h('div', { class: 'rv-rulemore' }, `${key}: ${value.length} `, h('details', { class: 'rv-ruleall' }, h('summary', null, strings.review.showAll(value.length)), items(value)))
      : h('span', { class: 'rv-rulemore' }, `${key}: `, items(value))));
  const noted = (card.notes || []).includes('no_approval_required');
  return h('section', { class: 'rv-approval', 'aria-label': B.approval },
    h('h4', null, B.approval, ' ', h('span', { class: `badge plain ${card.approvalRequired ? 'warn' : 'muted'} rv-required` }, card.approvalRequired ? B.required : B.notRequired)),
    h('p', { class: 'rv-mode' }, B.mode, ' ', h('code', null, String(need.effectiveMode ?? '')),
      modes.length ? [' · ', B.layerModes, ' ', modes.map(([layer, mode], at) => [at ? ', ' : '', layerPill(layer), ' ', h('code', null, String(mode))])] : null),
    rules.length ? h('ul', { class: 'plain rv-rules' }, rules.map((rule) => h('li', null,
      h('code', { class: 'rv-rule' }, [rule.rule, rule.reason].filter(Boolean).join(' · ')), ' ', h('span', { class: 'rv-rulemsg' }, String(rule.message ?? '')), ' ', more(rule)))) : null,
    noted || !card.approvalRequired ? h('p', { class: 'note strong rv-noapproval' },
      B.noApproval(card.explicitApproval.configKey, card.explicitApproval.operationTypes.join(', '))) : null);
}

// The decisions of a request that another window changed after the press, as the page says them when the
// answer is here. The batch (or the record) holds what was sent; nothing is dropped without a word.
// `items` is changedAfter(); `kind` 'prepare' (on the card of the batch) or 'defers' (in the tray). The
// first CHANGED_LINES are listed, the rest counted.
export const CHANGED_LINES = 50;
export function changedLines(items, kind, strings = S) {
  const R = strings.review;
  const C = R.changedAfter;
  const word = (decision) => R.decision[decision] || decision;
  const more = items.length - CHANGED_LINES;
  return [h('strong', null, C.title[kind](items.length)), ' ', h('span', { class: 'note' }, C.note[kind]),
    h('ul', { class: 'rv-changedlist' }, items.slice(0, CHANGED_LINES).map((item) => h('li', { dataset: { edge: item.edgeId } },
      item.from && item.to ? h('span', { class: 'key' }, `${item.from} → ${item.to}`) : h('code', null, item.edgeId), ' · ', C.sent(word(item.sent.decision)), ' · ',
      !item.last ? C.lastNone : item.last.decision !== item.sent.decision ? C.last(word(item.last.decision)) : item.last.note !== item.sent.note ? C.lastNote : C.lastRevision))),
    more > 0 ? h('p', { class: 'note' }, R.listMore(more)) : null];
}

// The decisions of the batch, one row each, in the order they were sent: the Edge, both Nodes, the type,
// the status before and after, the note. While the batch still holds its Edges a row also says when its
// Edge changed since (such a decision is left out by [Prepare again]).
function decisionsTable(card, strings) {
  const R = strings.review;
  const T = R.batch.table;
  const holding = HOLDING_STATES.includes(card.state);
  const now = (row) => {
    if (!row.current) return h('span', { class: 'badge err plain rv-rowgone' }, T.gone);
    if (row.current.revision !== row.revision) return h('span', { class: 'badge warn plain rv-rowchanged' }, T.changed(row.revision, row.current.revision));
    return h('span', { class: 'sub rv-rowsame' }, T.same);
  };
  const heads = [T.edge, T.from, T.type, T.to, T.status, T.note, ...(holding ? [T.now] : [])];
  return h('div', { class: 'rv-tablewrap scroll', role: 'region', 'aria-label': T.caption, tabindex: '0' },
    h('table', { class: 'rv-table' },
      h('caption', { class: 'sr-only' }, T.caption),
      h('thead', null, h('tr', null, heads.map((text) => h('th', { scope: 'col' }, text)))),
      h('tbody', null, card.decisions.map((row) => h('tr', { dataset: { edge: row.edgeId, decision: row.decision } },
        h('td', null, h('code', { class: 'rv-edgeid' }, row.edgeId), h('div', { class: 'sub' }, h('code', null, row.operationId))),
        h('td', null, endCell(row.from)),
        h('td', null, h('code', null, row.type)),
        h('td', null, endCell(row.to)),
        // The pair of statuses is shown as the model words with an arrow; a screen reader gets it as one sentence.
        h('td', { class: 'rv-change' }, h('span', { class: `rv-word rv-word-${row.decision}` }, R.decision[row.decision] || row.decision), ' ',
          h('span', { 'aria-hidden': 'true' }, h('span', { class: `st st-${row.statusBefore}` }, row.statusBefore), ' → ', h('span', { class: `st st-${row.statusAfter}` }, row.statusAfter)),
          h('span', { class: 'sr-only' }, T.change(row.statusBefore, row.statusAfter))),
        h('td', { class: 'rv-cardnote' }, row.note || ''),
        holding ? h('td', null, now(row)) : null)))));
}

// The card of one batch (the answer of POST /api/review/sessions and GET /api/review/sessions/{id}):
// read-only. What was prepared, the hash to check in the terminal, why an approval is required, and the
// lines to copy. It says what happens next in words; the GUI itself neither approves nor applies.
// The lines to copy, with their step numbers, [Copy] and the words about `yes <hash8>`, are on an open
// batch only. A batch that needs re-prepare says that `inspan apply` refuses it and what to do; one that was
// replaced or abandoned says that its files are still in its folder and could still be applied from a terminal.
// `view` = {edit (`gui.edit` as it came: a card on a server started with --read-only, false, says how to get
// [Prepare again] and [Abandon]; one on a server that knows no such mode, absent, says nothing of it), posting,
// armed (the [Abandon] question is open), notice (children: what a refused abandon said), changed
// (changedAfter(): decisions changed after the press that made this batch), onCopy(box, text, said), onAgain(),
// onAbandon(), onArm(on), onOpen(id), onBack()}.
export function sessionCard(card, view, strings = S) {
  const R = strings.review;
  const B = R.batch;
  const open = card.state === 'open';
  // What [Abandon] frees: a suggested Edge returns to the queue, a reopened one stays rejected.
  const back = card.counts.confirm + card.counts.reject;
  const stay = card.counts.reopen;
  const next = open ? (card.approvalRequired ? B.next.open : B.next.openNoApproval)
    : card.state === 'abandoned' ? B.next.abandoned(back, stay) : (B.next[card.state] || '');
  const closed = card.state === 'abandoned' || card.state === 'superseded';
  const link = (id) => h('button', { type: 'button', class: 'link rv-batchlink', title: B.open, onclick: () => view.onOpen(id) }, h('code', null, id));
  const busy = Boolean(view.posting);
  const act = (name, label, action, extra = {}) => h('button', { type: 'button', class: `small rv-${name}`, onclick: () => { if (!busy) action(); },
    ...(busy ? { 'aria-disabled': 'true' } : {}), ...extra }, label);
  const canAgain = card.canPrepareAgain && view.edit === true;
  const canAbandon = card.canAbandon && view.edit === true;
  const actions = [];
  if (canAgain) actions.push(act('again', B.prepareAgain, view.onAgain, { title: B.prepareAgainTitle }));
  if (canAbandon && !view.armed) actions.push(act('abandon', B.abandon, () => view.onArm(true)));
  if (canAbandon && view.armed) {
    actions.push(h('span', { class: 'rv-abandonask' }, B.abandonAsk(back, stay)),
      act('abandonyes', view.posting === 'abandon' ? B.abandoning : B.abandonYes, view.onAbandon, view.posting === 'abandon' ? { 'aria-busy': 'true' } : {}),
      act('abandonno', B.abandonNo, () => view.onArm(false)));
  }
  const offered = card.canPrepareAgain || card.canAbandon;
  return h('article', { class: 'rv-cardbody', dataset: { session: card.id, state: card.state } },
    h('header', { class: 'rv-cardhead' },
      h('h3', null, B.title, ' ', h('code', { class: 'rv-hash8' }, card.hash8)), stateBadge(card.state, strings),
      h('span', { class: 'sub' }, B.created(localTime(card.createdAt))),
      card.abandonedAt ? h('span', { class: 'sub' }, B.abandonedAt(localTime(card.abandonedAt))) : null,
      h('button', { type: 'button', class: 'ghost small rv-cardback', onclick: () => view.onBack() }, B.back)),
    h('p', { class: 'rv-next', role: 'note' }, next, open ? [' ', h('strong', null, B.never)] : null),
    card.supersedes ? h('p', { class: 'rv-replaces' }, B.supersedes, ' ', link(card.supersedes)) : null,
    card.supersededBy ? h('p', { class: 'rv-replacedby' }, B.supersededBy, ' ', link(card.supersededBy)) : null,
    h('dl', { class: 'facts rv-cardfacts' },
      h('dt', null, B.hash), h('dd', { class: 'rv-hash' }, hashParts(card), open && card.approvalRequired ? h('div', { class: 'note rv-hashnote' }, B.hashNote(card.hash8)) : null),
      h('dt', null, B.decisions), h('dd', null, B.counts(card.counts.confirm, card.counts.reject, card.counts.reopen)),
      h('dt', null, B.impact), h('dd', { class: 'rv-impact' }, B.impactCount(card.impactCount)),
      h('dt', null, 'ChangeSet'), h('dd', null, h('code', null, card.changeSetId)),
      h('dt', null, 'Proposal'), h('dd', null, h('code', null, card.proposalId)),
      h('dt', null, B.folder), h('dd', null, h('code', { class: 'path' }, card.folder))),
    approvalBlock(card, strings),
    open ? commandsBlock(card, { onCopy: view.onCopy, strings }) : null,
    closed ? h('p', { class: 'rv-closednote', role: 'note' }, B.closed.files, ' ', h('code', { class: 'path' }, card.folder), '. ', B.closed.lines) : null,
    (card.notes || []).includes('precondition_conflict') ? h('p', { class: 'rv-conflict', role: 'note' }, B.conflict(Boolean(card.approvalRequired))) : null,
    // Esc on the question answers it as [Keep] does.
    actions.length || offered || view.notice ? h('div', { class: 'rv-cardactions', onkeydown: (event) => {
      if (event.key !== 'Escape' || !view.armed || busy) return;
      event.preventDefault();
      event.stopPropagation();
      view.onArm(false);
    } }, actions,
    offered && view.edit === false ? h('span', { class: 'note rv-cardeditoff' }, B.editOff) : null,
    view.notice ? h('div', { class: 'rv-refused rv-cardnotice', role: 'alert' }, view.notice) : null) : null,
    view.changed && view.changed.length ? h('div', { class: 'rv-changed', role: 'note' }, changedLines(view.changed, 'prepare', strings)) : null,
    decisionsTable(card, strings));
}
