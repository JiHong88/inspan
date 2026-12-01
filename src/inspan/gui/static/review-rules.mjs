// The Review tab's rules, without its screen (review.mjs): the caps of its lists and its requests, the draft
// kept in this browser (no DOM; tests/review.test.mjs), the address of the tab, the order and the words of
// the list, and the few small parts every part of the screen draws with. review.mjs re-exports what the
// other modules of the page and the tests import from it.
import { h, layerTextVar, layerVar } from './dom.mjs';
import { DIRS } from './focus.mjs';
import { S } from './i18n.mjs';
import { BATCH_DECISIONS, NOTE_CHARS, SESSION_ID, noteFit } from './review-batch.mjs';

export const PAGE = 50; // rows of one page: the most the server gives
export const NOTE_MAX = NOTE_CHARS; // characters of one decision's note (it will travel in a 500-character sourceRefs item)
export const DRAFT_KEY = 'inspan:review-draft';
export const EVIDENCE_REST_MS = 150; // the cursor rests this long on a row before its evidence is asked for
export const EDGE_TYPES = ['constrained_by', 'depends_on', 'implements', 'related_to', 'verifies'];
export const LIST_FOLD = 5; // lines a list of the tray shows until "Show all" is pressed
export const LIST_CAP = 500; // lines a list of the tray draws at most; what is over is counted
export const CHECK_DEFERS = 50; // drafted defers and undefers that no page showed, read one by one in one reading at most
export const CHECK_AT_ONCE = 4; // requests of that check on their way at a time
export const HELD_PAGES = 4; // pages of the batched list read to learn which drafted Edges a batch holds
export const SEEK_PAGES = 40; // pages a link of the tray turns at most to find its row
export const LOST_PAGES = 25; // pages of the deferred list read after a [Save defers] whose answer did not come
export const STORED_MAX = 200; // Edges and left-out decisions read of a stored `replaces`: far more than a batch holds
const NAME_MAX = 80; // characters of a Node key kept with a draft entry
const EDGE_ID = /^[A-Za-z0-9_-]{3,80}$/;
const HASH8 = /^[0-9a-f]{8}$/;
export const LANE = new RegExp(`^L[0-6]-L[0-6]-(${EDGE_TYPES.join('|')})$`);
export const SIDE_VIEWS = ['batched', 'deferred', 'rejected']; // the lists beside the queue: each has an entry and an address
export const LISTS = ['queue', ...SIDE_VIEWS]; // the entries above the lanes, in their order
const PAIR = /^L[0-6]-L[0-6]$/;
const NODE_ID = /^[A-Za-z0-9_-]{3,80}$/;
// The Edge status each decision starts from. A drafted Edge that has another status left its list.
export const EXPECTS = { confirm: 'suggested', reject: 'suggested', defer: 'suggested', reopen: 'rejected', undefer: 'suggested' };
export const EVIDENCE_KEPT = 30; // evidence answers kept per reading of the model; the one read longest ago goes first

// --- the draft (no DOM; tests/review.test.mjs) -----------------------------------------------------

// One draft per project: a GUI started later on the same address for another project has its own.
export const draftKey = (projectRoot) => `${DRAFT_KEY}:${projectRoot}`;

// A note as the server takes it: cut to NOTE_MAX characters, counted as code points (the schema that
// carries it counts so), and without the characters a note cannot hold (review-batch.mjs noteFit). The
// server refuses a longer note or one with such a character; it cuts and drops nothing itself.
export const clampNote = (text) => noteFit(text).text;

// What a draft entry keeps of the row it was decided on, to name its Edge in the tray and to open the
// list it is in: the two Node keys as the row shows them and the lane of the row. Nothing else (no
// title, no path, no evidence). Each is kept only when it has the shape and the length the page writes.
export function entryNames(item) {
  const key = (value) => typeof value === 'string' && value.length > 0 && value.length <= NAME_MAX;
  return { ...(item && key(item.from) && key(item.to) ? { from: item.from, to: item.to } : {}),
    ...(item && typeof item.lane === 'string' && LANE.test(item.lane) ? { lane: item.lane } : {}) };
}

// The names of an Edge as a list row or an evidence answer has it.
export const namesOf = (edge) => entryNames({ from: edge.from ? edge.from.key : null, to: edge.to ? edge.to.key : null, lane: edge.lane });

// The stored draft as Map(edgeId -> {edgeId, decision, revision, note, from?, to?, lane?}). `revision`
// is the Edge revision the viewer saw when deciding; `from`, `to` and `lane` are entryNames() (an entry
// stored without them is named by its Edge id). Blocked storage, or text that is no draft, is an empty
// draft; an entry that is not of the shape the page writes is left out.
export function draftRead(storage, key) {
  const draft = new Map();
  try {
    const stored = JSON.parse(storage.getItem(key) || 'null');
    for (const item of (stored && Array.isArray(stored.entries) ? stored.entries : [])) {
      const valid = item && typeof item.edgeId === 'string' && EDGE_ID.test(item.edgeId) && Object.hasOwn(EXPECTS, item.decision)
        && Number.isInteger(item.revision) && item.revision >= 1;
      if (valid && !draft.has(item.edgeId)) {
        draft.set(item.edgeId, { edgeId: item.edgeId, decision: item.decision, revision: item.revision, note: clampNote(item.note), ...entryNames(item) });
      }
    }
  } catch {
    // nothing stored that can be read: the screen starts with an empty draft
  }
  return draft;
}

// The batch the next [Prepare batch] replaces, kept with the draft: {id, edgeIds, leftOut, hash8?, holds?}
// (the session, the Edges whose decisions [Prepare again] put back, and the decisions it left out because
// their Edge changed: [{edgeId, decision, why, revision, currentRevision, from?, to?, lane?}]), or null. It
// is stored so that a page load between [Prepare again] and [Prepare batch] does not send those decisions
// as a batch of their own, which the batch that still holds their Edges would block, and so that every
// window says which decisions were left out. `hash8` names the batch in a sentence, and `holds` is what
// the batch holds of each Edge put back ([{edgeId, decision, revision, note}]): against it the page tells
// which of those decisions were changed here (changedRestored). Checked like the rest of the stored draft.
export function draftReplaces(storage, key) {
  try {
    const stored = JSON.parse(storage.getItem(key) || 'null');
    const said = stored && stored.replaces;
    if (!said || typeof said.id !== 'string' || !SESSION_ID.test(said.id) || !Array.isArray(said.edgeIds)) return null;
    const leftOut = [];
    for (const item of (Array.isArray(said.leftOut) ? said.leftOut.slice(0, STORED_MAX) : [])) {
      const valid = item && typeof item.edgeId === 'string' && EDGE_ID.test(item.edgeId) && BATCH_DECISIONS.includes(item.decision) && ['changed', 'gone'].includes(item.why)
        && Number.isInteger(item.revision) && (item.currentRevision === null || Number.isInteger(item.currentRevision));
      if (valid) leftOut.push({ edgeId: item.edgeId, decision: item.decision, why: item.why, revision: item.revision, currentRevision: item.currentRevision, ...entryNames(item) });
    }
    const holds = [];
    for (const item of (Array.isArray(said.holds) ? said.holds.slice(0, STORED_MAX) : [])) {
      const valid = item && typeof item.edgeId === 'string' && EDGE_ID.test(item.edgeId) && BATCH_DECISIONS.includes(item.decision) && Number.isInteger(item.revision);
      if (valid) holds.push({ edgeId: item.edgeId, decision: item.decision, revision: item.revision, note: clampNote(item.note) });
    }
    return { id: said.id, edgeIds: said.edgeIds.filter((id) => typeof id === 'string' && EDGE_ID.test(id)).slice(0, STORED_MAX), leftOut,
      ...(typeof said.hash8 === 'string' && HASH8.test(said.hash8) ? { hash8: said.hash8 } : {}), ...(holds.length ? { holds } : {}) };
  } catch {
    return null;
  }
}

// Whether the draft is stored now. false: the browser refused, and the draft lives in this page only.
// A refused write also takes the stored copy away. Left there, that older draft would come back with
// the next page load: without the decisions made since, and with the ones the viewer changed as they
// were before. `replaces` (draftReplaces) is stored with the decisions; an empty draft replaces nothing.
export function draftWrite(storage, key, draft, replaces = null) {
  try {
    if (draft.size) storage.setItem(key, JSON.stringify({ version: 1, entries: [...draft.values()], ...(replaces ? { replaces } : {}) }));
    else storage.removeItem(key);
    return true;
  } catch {
    try {
      storage.removeItem(key);
    } catch {
      // the stored copy cannot be taken away either: draftStale() tells whether one is left
    }
    return false;
  }
}

// Whether a stored draft is left after a write was refused: an older one, which the next page load shows.
export function draftStale(storage, key) {
  try {
    return storage.getItem(key) !== null;
  } catch {
    return false;
  }
}

// What a drafted decision is worth against the Edge as the model has it now: 'gone' (the Edge is not
// in the list the decision starts from any more), 'changed' (another revision than the viewer saw:
// "check again") or 'ok'.
export function draftCheck(entry, edge) {
  if (edge.status !== EXPECTS[entry.decision]) return 'gone';
  return edge.revision !== entry.revision ? 'changed' : 'ok';
}

// Decisions by kind, without the Edges that left the queue (`gone`, a Set of Edge ids). `batch` is
// what one batch would hold: a defer or an undefer is not one of a batch's decisions.
export function draftCounts(draft, gone = new Set()) {
  const counts = { confirm: 0, reject: 0, defer: 0, reopen: 0, undefer: 0 };
  for (const entry of draft.values()) if (!gone.has(entry.edgeId)) counts[entry.decision] += 1;
  const batch = counts.confirm + counts.reject + counts.reopen;
  return { ...counts, batch, total: batch + counts.defer + counts.undefer };
}

// The draft of `key` as it is stored, without the decisions on `edgeIds` (the Edges a request that
// succeeded took over); what it replaces goes too when `replaced` says so. For a draft the page does
// not hold: the project of the page changed while the request was on its way.
export function draftSettle(storage, key, edgeIds, { replaced = false } = {}) {
  const draft = draftRead(storage, key);
  const replaces = replaced ? null : draftReplaces(storage, key);
  let taken = 0;
  for (const edgeId of edgeIds) if (draft.delete(edgeId)) taken += 1;
  if (taken || replaced) draftWrite(storage, key, draft, replaces);
  return taken;
}

// The toggles of a row: three for a suggested Edge of the queue, "reopen" alone for a rejected one,
// "undefer" alone for a deferred one. A row of the batched list has none: its batch decided it. Only a
// row whose decision [Prepare again] put back into the draft (`restored`) has the decisions a queue row
// of its status has, without the defer: the batch that holds the Edge is the one being replaced.
export function toggles(view, status, { restored = false } = {}) {
  if (view === 'queue' && status === 'suggested') return ['confirm', 'reject', 'defer'];
  if (view === 'rejected' && status === 'rejected') return ['reopen'];
  if (view === 'deferred' && status === 'suggested') return ['undefer'];
  if (view === 'batched' && restored && status === 'suggested') return ['confirm', 'reject'];
  if (view === 'batched' && restored && status === 'rejected') return ['reopen'];
  return [];
}

// --- the address ------------------------------------------------------------------------------------
// What the tab shows, a "scope": {kind: 'top'} (the lane that comes first), {kind: 'lane', pair, type},
// {kind: 'pair', pair}, {kind: 'node', node}, {kind: 'reach', dir, target, node} (the suggested Edges on
// the way of the reach of `target` in direction `dir` to `node`: the review entry of a break),
// {kind: 'view', view} (batched, deferred, rejected) or {kind: 'batch', id} (the card of one prepared batch).
// #review ↔ top, #review/pair/Lx-Ly[/<type>], #review/node/<Node ID>, #review/reach/<dir>/<target>/<node>,
// #review/view/<view>, #review/batch/<session id>.

export const isReviewAddress = (hash) => /^#review(\/|$)/.test(hash);

export function reviewRoute(scope) {
  if (scope.kind === 'lane') return `pair/${scope.pair}/${scope.type}`;
  if (scope.kind === 'pair') return `pair/${scope.pair}`;
  if (scope.kind === 'node') return `node/${scope.node}`;
  if (scope.kind === 'reach') return `reach/${scope.dir}/${scope.target}/${scope.node}`;
  if (scope.kind === 'view') return `view/${scope.view}`;
  if (scope.kind === 'batch') return `batch/${scope.id}`;
  return '';
}

export function reviewAddress(scope) {
  const route = reviewRoute(scope);
  return route ? `#review/${route}` : '#review';
}

// {scope, miss} for the parts of an address after #review. `miss` names what the address asked for
// that cannot be shown ('pair', 'type', 'node', 'reach', 'view', 'batch', 'extra' for an address of this tab with
// parts too many, or 'form' for anything else that is not an address of this tab); `scope` is then the
// nearest thing that can (for 'extra': what the address names without those parts).
export function parseReviewRoute(parts) {
  const [head = '', a = '', b = '', ...rest] = parts || [];
  const top = { kind: 'top' };
  const extra = (used) => ([a, b, ...rest].slice(used).some(Boolean) ? 'extra' : null);
  if (!head) return { scope: top, miss: extra(0) };
  if (head === 'pair') {
    if (!PAIR.test(a)) return { scope: top, miss: 'pair' };
    if (!b) return { scope: { kind: 'pair', pair: a }, miss: extra(2) };
    if (!EDGE_TYPES.includes(b)) return { scope: { kind: 'pair', pair: a }, miss: 'type' };
    return { scope: { kind: 'lane', pair: a, type: b }, miss: extra(2) };
  }
  if (head === 'node') return NODE_ID.test(a) ? { scope: { kind: 'node', node: a }, miss: extra(1) } : { scope: top, miss: 'node' };
  if (head === 'reach') {
    const [node = ''] = rest;
    if (!DIRS.includes(a) || !NODE_ID.test(b) || !NODE_ID.test(node)) return { scope: top, miss: 'reach' };
    return { scope: { kind: 'reach', dir: a, target: b, node }, miss: extra(3) };
  }
  if (head === 'view') return SIDE_VIEWS.includes(a) ? { scope: { kind: 'view', view: a }, miss: extra(1) } : { scope: top, miss: 'view' };
  if (head === 'batch') return SESSION_ID.test(a) ? { scope: { kind: 'batch', id: a }, miss: extra(1) } : { scope: { kind: 'view', view: 'batched' }, miss: 'batch' };
  return { scope: top, miss: 'form' };
}

// The same against the lanes of the summary: a lane or a pair the model has no Edge for is not shown.
export function resolveScope(scope, lanes) {
  if (scope.kind !== 'lane' && scope.kind !== 'pair') return { scope, miss: null };
  const inPair = lanes.filter((lane) => `${lane.from}-${lane.to}` === scope.pair);
  if (!inPair.length) return { scope: { kind: 'top' }, miss: 'pair' };
  if (scope.kind === 'lane' && !inPair.some((lane) => lane.type === scope.type)) return { scope: { kind: 'pair', pair: scope.pair }, miss: 'type' };
  return { scope, miss: null };
}

// The lane a bare #review opens: the first in the server's priority order that has rows left.
export function topLane(lanes) {
  return lanes.find((lane) => lane.place === 1) || null;
}

// The query of one page of the list, or null when there is no list to ask for: the queue is empty
// (`top` with no lane left), or a batch's card is shown.
export function listParams(scope, lanes, offset = 0) {
  if (scope.kind === 'batch') return null;
  const params = { kind: 'suggested_edges', view: scope.kind === 'view' ? scope.view : 'queue', limit: PAGE, offset };
  if (scope.kind === 'top') {
    const first = topLane(lanes);
    return first ? { ...params, pair: `${first.from}-${first.to}`, type: first.type } : null;
  }
  if (scope.kind === 'lane') return { ...params, pair: scope.pair, type: scope.type };
  if (scope.kind === 'pair') return { ...params, pair: scope.pair };
  if (scope.kind === 'node') return { ...params, node: scope.node };
  if (scope.kind === 'reach') return { ...params, reach: reachValue(scope) }; // alone: never with pair, type or node
  return params;
}

// The argument `reach` of a reach scope: <dir>.<target>.<node> (no Node ID holds a dot).
export const reachValue = (scope) => `${scope.dir}.${scope.target}.${scope.node}`;

// A list without the place of a page in it: the query that every page of one list shares.
export const listOf = (params) => JSON.stringify({ ...params, offset: 0 });

// --- the list ---------------------------------------------------------------------------------------

// The rows of a page as groups under their hub (the `to` Node), in the order they came: rows that
// follow each other with the same lane and hub are one group. A hub that comes back further down
// heads a second group; nothing is moved or merged.
export function hubGroups(items) {
  const groups = [];
  for (const row of items) {
    const last = groups[groups.length - 1];
    if (last && last.hub === row.hub && last.lane === row.lane) last.rows.push(row);
    else groups.push({ hub: row.hub, lane: row.lane, node: row.to, rows: [row] });
  }
  return groups;
}

// {from, to, type} of a lane id ("L2-L1-depends_on").
export function laneParts(id) {
  const [from = '', to = '', ...type] = String(id).split('-');
  return { from, to, type: type.join('-') };
}

// The Edges that run the other way from this one: the first the server names, then the further ones.
export const reverses = (edge) => [edge.reverse, ...(edge.reverseOthers || [])].filter(Boolean);

// Whether confirming this row as drafted would close a cycle with an Edge that runs the other way:
// the server says the two form one when both are confirmed (`cycle`), this row is drafted "confirm",
// and that counterpart is confirmed already or drafted "confirm" too. Any of the reverse Edges counts,
// not only the first. This is about a pair and the draft. The row's own `closesCycle` (flags()) is
// another thing: the server's word that this Edge alone closes a cycle with what is confirmed now.
export function draftedPairCycle(row, draft) {
  const mine = draft.get(row.id);
  if (!mine || mine.decision !== 'confirm') return false;
  return reverses(row).some((reverse) => {
    const theirs = draft.get(reverse.id);
    return Boolean(reverse.cycle) && (reverse.status === 'confirmed' || Boolean(theirs && theirs.decision === 'confirm'));
  });
}

// The "why here" words of a row, from the server's codes in their order, for one level of the list.
// A code speaks of the row's lane (`propagates`, `related_last`: the same for every row of the lane),
// of its hub (`hub_gain`: the same for every row of the hub) or of the row itself (`gain`, and a code
// this build does not know, which is shown as it is). Each is said once, where it belongs: by the
// head of the lane, by the head of the hub, on the row. `pill`: the row shows its impact pill, which
// is the word for `gain` there (the same number is not written a second time beside it).
const WHY_LEVEL = { propagates: 'lane', related_last: 'lane', hub_gain: 'hub' };
export function whyWords(row, level, strings = S, { pill = false } = {}) {
  const words = strings.review.why;
  return (row.why || []).filter((code) => (WHY_LEVEL[code] || 'row') === level && !(pill && code === 'gain')).map((code) => {
    if (code === 'hub_gain') return words.hub_gain(row.hubGain);
    if (code === 'gain') return words.gain(row.gain);
    return words[code] || code;
  });
}

// --- small parts every part of the screen draws with ------------------------------------------------
// The keyboard has no place: a browser puts the focus on the page body when the control that held it
// is hidden, switched off or taken out of the page.
export const adrift = () => !document.activeElement || document.activeElement === document.body;

export function layerPill(layer) {
  return h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, layer);
}

export const edgeName = (edge) => `${edge.from.key} → ${edge.to.key}`;
