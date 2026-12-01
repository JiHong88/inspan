// The write side of the Review tab: the rules of review-batch.mjs as functions, the card of a batch
// drawn on the stand-in DOM, and the screen (review.mjs) against the stand-in server, which answers a
// request that writes as the contract says and faults one the contract does not name.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { BATCH_DECISIONS, BLOCKED_REASONS, CHANGED_LINES, DEFER_ACTIONS, DEFER_MAX, HOLDING_STATES, LOST_SESSIONS, NOTE_CHARS, RULE_ITEMS, SESSION_ID, SESSION_NOTES, SESSION_PAGE,
  SESSION_STATES, blockedWords, changedAfter, changedLines, copyOrSelect, deferChunks, defersBody, defersState, draftParts, hashParts, holdsSent, lostAnswer, lostCandidates, lostDefers,
  noteFit, prepareBody, prepareState, refusalFacts, refusalOf, refusalWords, restoreParts, sameSent, sessionCard, sessionItem, stateBadge } from '../review-batch.mjs';
import { localTime } from '../dom.mjs';
import { DRAFT_KEY, NOTE_MAX, PAGE, clampNote, draftRead, draftReplaces, draftSettle, draftWrite } from '../review.mjs';
import { S } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { failedPanes } from '../wiring.mjs';
import { installDom, settled } from './fake-dom.mjs';
import { CONTRACT, body, bodyFaults, errorSample, requestFaults, sample } from './review-contract.mjs';
import { EDIT, FLOW_D, FLOW_E, HUB1, HUB2, KEY, PROJECT, REQ_A, REQ_B, REQ_C, browserData, cardOf, cardOn, countOf, draftOf, edgeRow, entriesOf, focusOn, focused, gets, kinds,
  lane, like, linesOf, memory, model, mount, namesOf, opened, prepareIn, press, refusal, seen, shownButtons, spoken, stored, storedReplaces, storedWhole, trayOf } from './review-standin.mjs';

const entry = (edgeId, decision, revision = 1, note = '') => ({ edgeId, decision, revision, note });
const draftMap = (...entries) => new Map(entries.map((item) => [item.edgeId, item]));
const OPEN = sample('session', 'an open batch that needs an approval').result;
const APPLIED = sample('session', 'a batch that needed no approval and replaced another, applied; one of its Edges is gone since').result;
const REPLACED = sample('session', 'a batch that was replaced').result;
const ABANDONED = sample('session', 'a batch that was abandoned').result;
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// The handlers of a card that a test does not look at.
const idle = { edit: true, posting: null, armed: false, notice: null, onCopy() {}, onAgain() {}, onAbandon() {}, onArm() {}, onOpen() {}, onBack() {} };

function withDom(t) {
  const dom = installDom();
  t.after(dom.remove);
  return dom;
}

// The stand-in DOM for the length of one call (a test of a rule that draws a little).
function withDomOnce(run) {
  const dom = installDom();
  try {
    run();
  } finally {
    dom.remove();
  }
}

// --- what the page knows by heart ---------------------------------------------------------------------
test('the lists, the limits and the words of the write side are the contract\'s', () => {
  const { values } = CONTRACT;
  assert.deepEqual(BATCH_DECISIONS, values.decisions);
  assert.deepEqual(DEFER_ACTIONS, values.deferActions);
  assert.deepEqual(SESSION_STATES, values.sessionStates);
  assert.deepEqual(HOLDING_STATES, values.holdingStates);
  assert.deepEqual(BLOCKED_REASONS, values.blockedReasons);
  assert.deepEqual(SESSION_NOTES, values.sessionNotes);
  assert.equal(DEFER_MAX, values.deferMax);
  assert.equal(SESSION_PAGE, values.sessionPage);
  assert.equal(NOTE_MAX, values.noteChars);
  // What a note may hold has one definition, the contract's; the page keeps a copy of it to cut a note before it is sent.
  assert.equal(NOTE_CHARS, values.noteChars);
  assert.ok(!BATCH_DECISIONS.includes('defer'), 'a defer is never one of a batch\'s decisions');
  for (const [language, strings] of [['en', S], ['ko', KO]]) {
    const R = strings.review;
    for (const state of values.sessionStates) {
      assert.equal(typeof R.batch.states[state], 'string', `${language} ${state}`);
      assert.equal(typeof R.batch.stateTitle[state], 'string', `${language} ${state}`);
    }
    // What comes next is a sentence; for an abandoned batch it counts the Edges that are free again.
    for (const state of values.sessionStates.filter((name) => name !== 'open')) assert.equal(typeof R.batch.next[state], state === 'abandoned' ? 'function' : 'string', `${language} ${state}`);
    for (const reason of values.blockedReasons) assert.ok(['string', 'function'].includes(typeof R.refused.reason[reason]), `${language} ${reason}`);
    for (const decision of [...values.decisions, ...values.deferActions]) assert.equal(typeof R.decision[decision], 'string', `${language} ${decision}`);
    for (const view of values.views) assert.equal(typeof R.entries[view], 'string', `${language} ${view}`);
    for (const approval of [true, false]) assert.match(R.batch.conflict(approval), /PRECONDITION_CONFLICT/, language);
    assert.match(R.batch.next.open, /yes/, `${language}: what the terminal asks for`);
    for (const words of [R.prepareEditOff, R.batch.editOff, R.defersWhy.editOff, R.deferredNoteOff, R.refused.code.METHOD_NOT_ALLOWED]) {
      assert.match(words, /--read-only/, language);
      assert.doesNotMatch(words, /--edit/, language);
    }
    for (const words of [R.prepareEditOff, R.batch.editOff, R.defersWhy.editOff, R.deferredNoteOff]) assert.match(words, /--read-only.*inspan gui.*--read-only/, language);
  }
  for (const id of [OPEN.id, '20261110T013000123456Z-9f8e7d6c'.slice(0, 57), 'abc']) assert.ok(SESSION_ID.test(id), id);
  for (const id of ['ab', 'a/b', 'a.b', '', 'a'.repeat(58), '../x']) assert.ok(!SESSION_ID.test(id), id);
});

test('every error the contract lists has a sentence of its own in both languages, whichever button was refused', () => {
  const codes = new Set();
  for (const [name, { status, body: said }] of Object.entries(CONTRACT.errors)) {
    const error = { code: said.error.code, status, message: said.error.message, details: said.error };
    codes.add(error.code);
    for (const kind of ['prepare', 'defers', 'abandon']) {
      const words = [S, KO].map((strings) => refusalWords(refusalOf(kind, error, ['e_gone', 'e_twice']), strings, () => null));
      for (const [at, text] of words.entries()) {
        assert.equal(typeof text, 'string', `${name} (${error.code}), ${kind}, ${at ? 'ko' : 'en'}: the code has no sentence`);
        assert.ok(text.length > 12 && !text.includes('undefined') && !text.includes('null'), `${name}: ${text}`);
        assert.notEqual(text, [S, KO][at].review.refused.code.other, `${name}: not the sentence of an error the page does not know`);
      }
      assert.notEqual(words[0], words[1], `${name}: said in the language of the page`);
      assert.match(words[1], /[가-힣]/, name);
    }
  }
  assert.ok(codes.size >= 6, 'the contract lists the codes of the write side');
  // The codes a request that writes can meet beside those: each has its sentence too.
  for (const code of ['GUI_BUSY', 'STORE_BUSY', 'COMPILE_ERROR', 'RECOVERY_REQUIRED', 'METHOD_NOT_ALLOWED', 'INVALID_INPUT']) {
    for (const strings of [S, KO]) assert.equal(typeof refusalWords(refusalOf('prepare', { code, status: 409, message: 'm' }), strings, () => null), 'string', code);
  }
  assert.equal(refusalWords(refusalOf('prepare', { code: 'SOMETHING_NEW', status: 418, message: 'm' }), S, () => null), null, 'a code this build does not know has none: the page falls back');
  // The two that carry numbers say them.
  const full = errorSample('defers that cannot be saved because the folder holds too many records').body.error;
  for (const strings of [S, KO]) {
    const words = refusalWords(refusalOf('defers', { code: full.code, status: 409, message: full.message, details: full }), strings);
    assert.ok(words.includes(String(full.files)) && words.includes(String(full.limit)), words);
  }
});

test('what a note may hold: half of a surrogate pair is taken out, the rest is cut to the length the contract gives, and both are counted', () => {
  const { noteChars } = CONTRACT.values;
  assert.deepEqual(noteFit('a\u0000\u202e\u2028b'), { text: 'a\u0000\u202e\u2028b', removed: 0, cut: 0 }, 'every whole character is kept');
  assert.deepEqual(noteFit('tab\there\nline\r\n'), { text: 'tab\there\nline\r\n', removed: 0, cut: 0 }, 'tab and the line ends stay');
  assert.deepEqual(noteFit('x'.repeat(noteChars)), { text: 'x'.repeat(noteChars), removed: 0, cut: 0 });
  assert.deepEqual(noteFit(`${'가'.repeat(noteChars)}나다라`), { text: '가'.repeat(noteChars), removed: 0, cut: 3 }, 'characters, not bytes or UTF-16 units');
  assert.deepEqual(noteFit(`${'😀'.repeat(noteChars)}😀`), { text: '😀'.repeat(noteChars), removed: 0, cut: 1 });
  assert.deepEqual(noteFit(`\udc00${'y'.repeat(600)}\ud800`), { text: 'y'.repeat(noteChars), removed: 2, cut: 110 }, 'cleaned first, then cut: a lone half takes no room');
  assert.deepEqual(noteFit('a\ud83db'), { text: 'ab', removed: 1, cut: 0 }, 'half of a surrogate pair is no character the server can store');
  for (const none of [undefined, null, 7, {}]) assert.deepEqual(noteFit(none), { text: '', removed: 0, cut: 0 });
  // The stand-in server refuses what the contract refuses: a fitted note passes, the raw one does not.
  const raw = 'y'.repeat(noteChars + 1);
  assert.deepEqual(bodyFaults('prepare', prepareBody([entry('e_abc', 'confirm', 1, noteFit(raw).text)])), []);
  assert.notDeepEqual(bodyFaults('prepare', prepareBody([entry('e_abc', 'confirm', 1, raw)])), []);
  assert.notDeepEqual(bodyFaults('defers', defersBody([entry('e_abc', 'defer', 1, raw)])), []);
});

test('a decision is "as it was sent" while its decision, its revision and its note are; what changed after the press is named with what was sent and what the draft said last', () => {
  const sent = { edgeId: 'e_1', decision: 'confirm', revision: 2, note: 'n' };
  assert.equal(sameSent({ ...sent }, sent), true);
  assert.equal(sameSent({ ...sent, from: 'A', to: 'B', lane: 'L2-L1-depends_on' }, sent), true, 'the names of the row are not part of what is sent');
  assert.equal(sameSent({ ...sent, note: '' }, { ...sent, note: '   ' }), true, 'a note that says nothing is no note either way');
  for (const now of [undefined, { ...sent, decision: 'reject' }, { ...sent, revision: 3 }, { ...sent, note: 'other' }, { ...sent, note: '' }]) assert.equal(sameSent(now, sent), false, JSON.stringify(now));
  const draft = draftMap(entry('e_1', 'reject', 2, 'n'), entry('e_2', 'confirm', 1, 'new'), entry('e_3', 'confirm', 4, ''), entry('e_5', 'defer'));
  const request = [{ ...entry('e_1', 'confirm', 2, 'n'), from: 'PRD-001', to: 'BIZ-001', lane: 'L2-L1-depends_on' }, entry('e_2', 'confirm', 1, 'old'), entry('e_3', 'confirm', 3, ''), entry('e_4', 'reject'), entry('e_5', 'defer')];
  const changed = changedAfter(request, draft);
  assert.deepEqual(changed, [
    { edgeId: 'e_1', from: 'PRD-001', to: 'BIZ-001', lane: 'L2-L1-depends_on', sent: { decision: 'confirm', note: 'n' }, last: { decision: 'reject', note: 'n' } },
    { edgeId: 'e_2', sent: { decision: 'confirm', note: 'old' }, last: { decision: 'confirm', note: 'new' } },
    { edgeId: 'e_3', sent: { decision: 'confirm', note: null }, last: { decision: 'confirm', note: null } },
    { edgeId: 'e_4', sent: { decision: 'reject', note: null }, last: null }], 'e_5 is as it was sent');
  withDomOnce(() => {
    for (const [strings, kind] of [[S, 'prepare'], [KO, 'defers']]) {
      const C = strings.review.changedAfter;
      const D = strings.review.decision;
      const [title, note, list] = changedLines(changed, kind, strings).filter((part) => part && typeof part === 'object');
      assert.equal(title.textContent, C.title[kind](4));
      assert.equal(note.textContent, C.note[kind]);
      assert.deepEqual(list.querySelectorAll('li').map((item) => item.textContent), [`PRD-001 → BIZ-001 · ${C.sent(D.confirm)} · ${C.last(D.reject)}`, `e_2 · ${C.sent(D.confirm)} · ${C.lastNote}`,
        `e_3 · ${C.sent(D.confirm)} · ${C.lastRevision}`, `e_4 · ${C.sent(D.reject)} · ${C.lastNone}`]);
    }
    const many = Array.from({ length: CHANGED_LINES + 7 }, (_, at) => ({ edgeId: `e_${at}`, sent: { decision: 'confirm', note: null }, last: null }));
    const parts = changedLines(many, 'prepare').filter((part) => part && typeof part === 'object');
    assert.equal(parts[2].querySelectorAll('li').length, CHANGED_LINES, 'a long list is cut');
    assert.equal(parts.at(-1).textContent, S.review.listMore(7), 'and says how many more there are');
  });
});

test('a request whose answer did not come: which errors are no answer, which batches could be the one it made, and what the deferred list says of its items', () => {
  for (const error of [{ code: 'NETWORK', status: 0 }, { code: 'TIMEOUT', status: 0 }, { code: 'INTERNAL_ERROR', status: 502, details: null }, { code: 'INTERNAL_ERROR', status: 500 },
    { code: 'INTERNAL_ERROR', status: 200, details: null }, { code: 'INTERNAL_ERROR', status: 201 }]) { // a success whose body could not be read
    assert.equal(lostAnswer(error), true, JSON.stringify(error));
  }
  for (const error of [null, { code: 'ABORTED', status: 0 }, { code: 'INTERNAL_ERROR', status: 500, details: { code: 'INTERNAL_ERROR', message: 'the server said so itself' } },
    { code: 'WORK_WRITE_FAILED', status: 500, details: { code: 'WORK_WRITE_FAILED' } }, { code: 'REVIEW_BLOCKED', status: 409, details: {} }, { code: 'GUI_BUSY', status: 423, details: {} },
    { code: 'NOT_FOUND', status: 404 }, { code: 'INTERNAL_ERROR', status: 400, details: null }, { code: 'INTERNAL_ERROR', status: 499 }, { code: 'INTERNAL_ERROR', status: 302 },
    { code: 'INTERNAL_ERROR', status: 200, details: { code: 'INTERNAL_ERROR', message: 'an error object in a 200' } }]) {
    assert.equal(lostAnswer(error), false, JSON.stringify(error));
  }
  const sent = [entry('e_1', 'confirm'), entry('e_2', 'reject', 3), entry('e_3', 'confirm')];
  const item = (id, extra = {}) => ({ id, state: 'open', supersedes: null, counts: { confirm: 2, reject: 1, reopen: 0 }, ...extra });
  const items = [item('s_1'), item('s_2', { state: 'applied' }), item('s_3', { counts: { confirm: 1, reject: 1, reopen: 0 } }), item('s_4', { supersedes: 's_0' }), item('s_5'), item('s_6'), item('s_7')];
  assert.deepEqual(lostCandidates(items, sent).map((found) => found.id), ['s_1', 's_5', 's_6'], 'open, with the counts that were sent, replacing nothing; the first few of them');
  assert.equal(LOST_SESSIONS, 3);
  assert.deepEqual(lostCandidates(items, sent, 's_0').map((found) => found.id), ['s_4'], 'a batch that was to replace another: the one that replaces it');
  const card = { state: 'open', decisions: [{ edgeId: 'e_3', decision: 'confirm', revision: 1 }, { edgeId: 'e_1', decision: 'confirm', revision: 1 }, { edgeId: 'e_2', decision: 'reject', revision: 3 }] };
  assert.equal(holdsSent(card, sent), true, 'exactly the Edges that were sent, with the decisions and the revisions that were sent');
  assert.equal(holdsSent({ ...card, state: 'needs_re_prepare' }, sent), false);
  assert.equal(holdsSent(card, sent.slice(0, 2)), false, 'a batch that holds more');
  assert.equal(holdsSent(card, [...sent, entry('e_4', 'confirm')]), false, 'or less');
  assert.equal(holdsSent(card, [entry('e_1', 'reject'), sent[1], sent[2]]), false, 'or another decision');
  assert.equal(holdsSent(card, [sent[0], entry('e_2', 'reject', 2), sent[2]]), false, 'or another revision');
  assert.equal(holdsSent(null, sent), false);
  const defers = [{ ...entry('e_1', 'defer'), lane: 'a' }, { ...entry('e_2', 'undefer'), lane: 'a' }, { ...entry('e_3', 'defer'), lane: 'b' }, { ...entry('e_4', 'undefer'), lane: 'b' }, { ...entry('e_5', 'defer'), lane: 'c' }];
  const parts = lostDefers(defers, new Map([['e_1', null], ['e_4', null], ['e_5', null]]), (item) => item.lane !== 'c' && item.lane !== 'b');
  assert.deepEqual([parts.done.map((item) => item.edgeId), parts.kept.map((item) => item.edgeId), parts.unknown.map((item) => item.edgeId), parts.other], [['e_1', 'e_2', 'e_5'], ['e_4'], ['e_3'], []],
    'in force as sent: a defer that is listed, an undefer that is not (when its part of the list was read whole); an Edge that is not listed in a part that was not read whole is not known');
  // A defer is the one that was sent only when its record carries the note that was sent, as the server stores it.
  const noted = [{ ...entry('e_1', 'defer'), note: ' my reason \n' }, { ...entry('e_2', 'defer'), note: 'my reason' }, { ...entry('e_3', 'defer'), note: '' }, { ...entry('e_4', 'defer'), note: '   ' },
    { ...entry('e_5', 'defer'), note: '' }, { ...entry('e_6', 'undefer'), note: 'x' }];
  const told = lostDefers(noted, new Map([['e_1', 'my reason'], ['e_2', 'their reason'], ['e_3', null], ['e_4', null], ['e_5', 'their reason']]));
  assert.deepEqual([told.done.map((item) => item.edgeId), told.other.map((item) => item.edgeId), told.kept, told.unknown], [['e_1', 'e_3', 'e_4', 'e_6'], ['e_2', 'e_5'], [], []],
    'deferred with another note (or with a note where none was sent): somebody else recorded that; an undefer has no note to compare');
});

test('a note is sent never longer than the server takes', () => {
  assert.equal(clampNote(`${'가'.repeat(489)}\ud800나다`), `${'가'.repeat(489)}나`, 'cleaned first, then cut: a lone half takes no room');
  const sent = prepareBody([entry('e_abc', 'confirm', 1, clampNote(`x\u0002${'y'.repeat(600)}`))]);
  assert.deepEqual(bodyFaults('prepare', sent), []);
  assert.equal([...sent.decisions[0].note].length, 490);
});

// --- what is sent ---------------------------------------------------------------------------------------
test('the draft splits into what a batch holds and what the defers record takes; an Edge that left its list is in neither', () => {
  const draft = draftMap(entry('e_1', 'confirm'), entry('e_2', 'defer'), entry('e_3', 'reject'), entry('e_4', 'reopen'), entry('e_5', 'undefer'), entry('e_6', 'confirm'), entry('e_7', 'defer'),
    entry('e_8', 'reject'), entry('e_9', 'confirm'), entry('e_10', 'defer'));
  const checks = new Map([['e_1', 'ok'], ['e_3', 'changed'], ['e_6', 'gone'], ['e_7', 'gone'], ['e_5', 'changed'], ['e_9', 'held'], ['e_10', 'held']]);
  const parts = draftParts(draft, checks);
  assert.deepEqual(parts.batch.map((item) => item.edgeId), ['e_1', 'e_3', 'e_4', 'e_8'], 'confirm, reject, reopen, in the order they were decided; none that a batch holds');
  assert.deepEqual(parts.defers.map((item) => item.edgeId), ['e_2', 'e_5']);
  assert.equal(parts.batchChanged, 1);
  assert.equal(parts.defersChanged, 1);
  assert.equal(parts.apart, 4, 'two whose Edge left its list and two whose Edge a batch holds are not sent');
  assert.deepEqual(draftParts(new Map(), new Map()), { batch: [], defers: [], batchChanged: 0, defersChanged: 0, apart: 0 });
});

test('[Prepare batch] sends each decision with the revision seen and its note, never a defer; "supersedes" only when a batch is replaced', () => {
  const draft = draftMap(entry('e_intake', 'confirm', 3, 'checked against the spec'), entry('e_screen', 'defer', 2, 'later'), entry('e_rule', 'reject', 1, '   '),
    entry('e_old', 'reopen', 7), entry('e_back', 'undefer', 1));
  const sent = prepareBody(draftParts(draft, new Map()).batch);
  assert.deepEqual(sent, { decisions: [{ edgeId: 'e_intake', decision: 'confirm', revision: 3, note: 'checked against the spec' },
    { edgeId: 'e_rule', decision: 'reject', revision: 1, note: null }, { edgeId: 'e_old', decision: 'reopen', revision: 7, note: null }] });
  assert.ok(!('supersedes' in sent), 'no batch is replaced');
  assert.ok(sent.decisions.every((item) => CONTRACT.values.decisions.includes(item.decision)));
  assert.deepEqual(bodyFaults('prepare', sent), [], 'a body the contract takes');
  const again = prepareBody(draftParts(draft, new Map()).batch, '20261109T220000Z-0f0e0d0c');
  assert.equal(again.supersedes, '20261109T220000Z-0f0e0d0c');
  assert.deepEqual(again.decisions, sent.decisions);
  assert.deepEqual(bodyFaults('prepare', again), []);
  assert.deepEqual(Object.keys(body('prepare', 'a batch that replaces a session')).sort(), Object.keys(again).sort(), 'the fields of the contract\'s own body');
});

test('[Save defers] sends every defer and undefer of the draft as one request', () => {
  const draft = draftMap(entry('e_intake', 'confirm', 3), entry('e_screen', 'defer', 2, 'ask the UX team'), entry('e_back', 'undefer', 1), entry('e_more', 'defer', 4));
  const sent = defersBody(draftParts(draft, new Map()).defers);
  assert.deepEqual(sent, { items: [{ edgeId: 'e_screen', revision: 2, action: 'defer', note: 'ask the UX team' }, { edgeId: 'e_back', revision: 1, action: 'undefer', note: null },
    { edgeId: 'e_more', revision: 4, action: 'defer', note: null }] });
  assert.deepEqual(bodyFaults('defers', sent), []);
});

test('the stand-in server faults a body the contract does not name', () => {
  const good = { decisions: [{ edgeId: 'e_abc', decision: 'confirm', revision: 1, note: null }] };
  assert.deepEqual(requestFaults('/api/review/sessions', null, { method: 'POST', body: good }), []);
  const faulty = [
    [{ decisions: [{ edgeId: 'e_abc', decision: 'defer', revision: 1 }] }, /decision=defer/],
    [{ decisions: [{ edgeId: 'e_abc', decision: 'confirm', revision: 1, approvedBy: 'me' }] }, /approvedBy is in no sample/],
    [{ decisions: [{ edgeId: 'e_abc', decision: 'confirm' }] }, /revision/],
    [{ decisions: [] }, /0 decisions/],
    [{ decisions: Array.from({ length: 51 }, (_, at) => ({ edgeId: `e_${at}00`, decision: 'confirm', revision: 1 })) }, /51 decisions/],
    [{ decisions: [{ edgeId: 'e_abc', decision: 'confirm', revision: 1, note: 'x'.repeat(491) }] }, /491 characters/],
    [{ decisions: good.decisions, approval: {} }, /approval is in no sample/],
    [[], /not an object/],
  ];
  for (const [sent, said] of faulty) assert.match(requestFaults('/api/review/sessions', null, { method: 'POST', body: sent }).join('; '), said);
  assert.match(requestFaults('/api/review/sessions/20261110T013000Z-1a2b3c4d/apply', null, { method: 'POST', body: {} }).join('; '), /is no route/, 'the contract has no route that applies');
  assert.match(requestFaults('/api/review/sessions/20261110T013000Z-1a2b3c4d/approve', null, { method: 'POST', body: {} }).join('; '), /is no route/, 'and none that approves');
  assert.match(requestFaults('/api/review/sessions/20261110T013000Z-1a2b3c4d/abandon', null, { method: 'POST', body: { force: true } }).join('; '), /force is in no sample/);
  assert.match(requestFaults('/api/review/defers', null, { method: 'POST', body: { items: [{ edgeId: 'e_abc', revision: 1, action: 'confirm' }] } }).join('; '), /action=confirm/);
  assert.match(requestFaults('/api/review/defers', { dryRun: 1 }, { method: 'POST', body: { items: [{ edgeId: 'e_abc', revision: 1, action: 'defer' }] } }).join('; '), /takes no arguments/);
});

// --- when the two buttons can be pressed -------------------------------------------------------------------
test('[Prepare batch] is off without a decision, over the batch size, with a decision to check again, on a model that cannot be prepared; busy while a request is on its way', () => {
  const summary = { canPrepare: true, batchMax: 3 };
  const parts = (...entries) => draftParts(draftMap(...entries), new Map());
  for (const strings of [S, KO]) {
    const W = strings.review.prepareWhy;
    const state = (fields) => prepareState({ edit: true, summary, parts: parts(entry('e_1', 'confirm')), posting: null, ...fields }, strings);
    assert.deepEqual(state({}), { off: false, busy: false, why: W.ready(1) });
    assert.deepEqual(state({ parts: parts() }), { off: true, busy: false, why: W.none });
    assert.deepEqual(state({ parts: parts(entry('e_1', 'defer'), entry('e_2', 'undefer')) }), { off: true, busy: false, why: W.defersOnly }, 'defers are not a batch');
    assert.deepEqual(state({ parts: parts(entry('e_1', 'confirm'), entry('e_2', 'reject'), entry('e_3', 'reopen')) }), { off: false, busy: false, why: W.ready(3) }, 'as many as a batch holds');
    assert.deepEqual(state({ parts: parts(entry('e_1', 'confirm'), entry('e_2', 'reject'), entry('e_3', 'reopen'), entry('e_4', 'confirm')) }), { off: true, busy: false, why: W.over(3) });
    assert.deepEqual(state({ parts: parts(entry('e_1', 'confirm'), entry('e_2', 'reject'), entry('e_3', 'reopen'), entry('e_4', 'defer')) }).off, false, 'a defer does not count against the batch size');
    assert.deepEqual(state({ parts: draftParts(draftMap(entry('e_1', 'confirm'), entry('e_2', 'reject')), new Map([['e_2', 'changed']])) }), { off: true, busy: false, why: W.check(1) });
    assert.deepEqual(state({ parts: draftParts(draftMap(entry('e_1', 'confirm'), entry('e_2', 'defer')), new Map([['e_2', 'changed']])) }).off, false, 'a defer to check again holds back the defers, not the batch');
    assert.deepEqual(state({ parts: draftParts(draftMap(entry('e_1', 'confirm'), entry('e_2', 'reject')), new Map([['e_2', 'gone']])) }), { off: false, busy: false, why: W.ready(1) }, 'an Edge that left the queue is not sent');
    assert.deepEqual(state({ parts: draftParts(draftMap(entry('e_1', 'confirm'), entry('e_2', 'reject')), new Map([['e_2', 'held']])) }), { off: false, busy: false, why: W.ready(1) }, 'nor one a batch holds');
    assert.deepEqual(state({ parts: draftParts(draftMap(entry('e_1', 'confirm'), entry('e_2', 'reject')), new Map([['e_1', 'held'], ['e_2', 'gone']])) }), { off: true, busy: false, why: W.apart },
      'a draft whose decisions are all set apart has decisions, and none to send');
    assert.deepEqual(state({ summary: { canPrepare: false, batchMax: 3 } }), { off: true, busy: false, why: W.blocked });
    assert.deepEqual(state({ summary: null }), { off: true, busy: false, why: W.summary }, 'the limits are not known yet');
    assert.deepEqual(state({ posting: 'prepare' }), { off: false, busy: true, why: W.sending }, 'not switched off: it keeps the keyboard, and a press does nothing');
    assert.deepEqual(state({ posting: 'prepare', parts: parts() }), { off: false, busy: true, why: W.sending }, 'whatever the viewer did to the draft meanwhile');
    assert.deepEqual(state({ posting: 'defers' }), { off: false, busy: true, why: W.busy });
    assert.deepEqual(state({ posting: 'abandon' }), { off: false, busy: true, why: W.busy });
    assert.deepEqual(state({ posting: 'abandon', parts: parts() }), { off: true, busy: false, why: W.none }, 'a button with nothing to send stays off while another request is on its way');
    assert.deepEqual(state({ posting: 'defers', summary: { canPrepare: false, batchMax: 3 } }), { off: true, busy: false, why: W.blocked });
    for (const text of [W.none, W.apart, W.defersOnly, W.over(3), W.check(1), W.blocked, W.summary, W.sending, W.busy, W.ready(1)]) assert.ok(text.length > 4, text);
  }
});

test('[Save defers] is off without a defer or with a defer to check again; more than one request takes go in several, and the hint says so; busy while a request is on its way', () => {
  const parts = (entries, checks = new Map()) => draftParts(draftMap(...entries), checks);
  for (const strings of [S, KO]) {
    const W = strings.review.defersWhy;
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_1', 'defer'), entry('e_2', 'undefer'), entry('e_3', 'confirm')]), posting: null }, strings),
      { off: false, busy: false, count: 2, why: W.ready(2) });
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_3', 'confirm')]), posting: null }, strings), { off: true, busy: false, count: 0, why: '' });
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_1', 'defer')], new Map([['e_1', 'changed']])), posting: null }, strings), { off: true, busy: false, count: 1, why: W.check(1) });
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_1', 'defer')]), posting: 'defers' }, strings), { off: false, busy: true, count: 1, why: W.sending });
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_1', 'defer')]), posting: 'prepare' }, strings), { off: false, busy: true, count: 1, why: '' });
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_3', 'confirm')]), posting: 'defers' }, strings), { off: false, busy: true, count: 0, why: W.sending }, 'its own request: it keeps the keyboard');
    assert.deepEqual(defersState({ edit: true, parts: parts([entry('e_3', 'confirm')]), posting: 'prepare' }, strings), { off: true, busy: false, count: 0, why: '' });
    // On a server started with --read-only the button says itself that the defers stay in the draft, and how to record them.
    assert.deepEqual(defersState({ edit: false, parts: parts([entry('e_1', 'defer')]), posting: null }, strings), { off: true, busy: false, count: 1, why: W.editOff });
    assert.match(W.editOff, /--read-only.*inspan gui.*--read-only/);
    assert.deepEqual(defersState({ edit: false, parts: parts([entry('e_3', 'confirm')]), posting: null }, strings), { off: true, busy: false, count: 0, why: '' }, 'with no defer there is nothing to say');
    assert.deepEqual(defersState({ edit: undefined, parts: parts([entry('e_1', 'defer')]), posting: null }, strings), { off: true, busy: false, count: 1, why: '' }, 'a server that knows no such mode');
    // More than one request takes: the button stays on, and the hint says in how many requests they go.
    const many = Array.from({ length: DEFER_MAX + 200 }, (_, at) => entry(`e_${at}`, 'defer'));
    assert.deepEqual(defersState({ edit: true, parts: parts(many), posting: null }, strings), { off: false, busy: false, count: DEFER_MAX + 200, why: W.several(DEFER_MAX + 200, 2) });
    assert.match(W.several(1200, 2), /1,?200.*2/, 'how many, and in how many requests');
    assert.deepEqual(defersState({ edit: true, parts: parts(many.slice(200)), posting: null }, strings), { off: false, busy: false, count: DEFER_MAX, why: W.ready(DEFER_MAX) }, 'as many as one request takes');
    assert.deepEqual(deferChunks(many).map((chunk) => chunk.length), [DEFER_MAX, 200], 'in the order of the draft');
    assert.deepEqual(deferChunks(many)[1][0], many[DEFER_MAX]);
    assert.deepEqual(deferChunks([]), []);
  }
});

// --- what a refusal says --------------------------------------------------------------------------------
test('a refusal keeps what the server said with its code: the blocked items by Edge, the cycle, the stale revisions, the session, the folder', () => {
  const blocked = refusalOf('prepare', refusal('decisions that cannot be prepared'));
  assert.equal(blocked.code, 'REVIEW_BLOCKED');
  assert.equal(blocked.kind, 'prepare');
  assert.equal(blocked.message, errorSample('decisions that cannot be prepared').body.error.message);
  assert.deepEqual([...blocked.blocked.keys()], ['e_gone', 'e_twice', 'e_moved', 'e_done', 'e_held', 'e_loop'], 'in the server\'s order');
  assert.deepEqual(blocked.blocked.get('e_moved'), [{ edgeId: 'e_moved', reason: 'revision', revision: 1, currentRevision: 2 }]);
  assert.equal(blocked.cycle, null);
  const twice = refusalOf('prepare', refusal({ code: 'REVIEW_BLOCKED', message: 'm', blocked: [{ edgeId: 'e_x1', reason: 'revision', revision: 1, currentRevision: 2 },
    { edgeId: 'e_x1', reason: 'overlap', sessionId: 's_1', sessionState: 'open' }, null, { reason: 'missing' }], cycle: null }));
  assert.deepEqual(twice.blocked.get('e_x1').map((item) => item.reason), ['revision', 'overlap'], 'every reason of one Edge');
  assert.equal(twice.blocked.size, 1, 'an item that names no Edge is not one');

  const whole = refusalOf('prepare', refusal('confirmed Edges of the model hold a cycle'));
  assert.equal(whole.blocked.size, 0);
  assert.deepEqual(whole.cycle, { nodeIds: ['n_biz_outbound', 'n_req_intake', 'n_biz_outbound'], nodeKeys: ['BIZ-001', 'PRD-003', 'BIZ-001'],
    edgeIds: ['e_outbound_intake', 'e_intake_outbound'], waiting: [] }, 'the Nodes by ID and by key; the model\'s own cycle waits on no batch');

  const stale = refusalOf('prepare', refusal('a target changed between the checks and the compile'));
  assert.deepEqual(stale.stale.map((item) => [item.targetId, item.currentRevision]), [['e_moved', 2], ['e_edited', 3], ['e_gone', undefined]]);
  const closed = refusalOf('abandon', refusal('a session that is closed'));
  assert.deepEqual([closed.code, closed.sessionId, closed.state], ['SESSION_CLOSED', '20261110T013000Z-1a2b3c4d', 'applied']);
  const half = refusalOf('prepare', refusal('a write that failed half way', 500));
  assert.deepEqual([half.folder, half.written], ['/work/app/design/gui/20261110T013000Z-1a2b3c4d', ['draft.json', 'proposal.json']]);
  const none0 = refusalOf('defers', refusal('a work folder that cannot be written'));
  assert.deepEqual([none0.status, none0.folder, none0.written], [500, '/work/app/design/gui/defers', []], 'nothing is on disk');
  const full = refusalOf('defers', refusal('defers that cannot be saved because the folder holds too many records'));
  assert.deepEqual([full.code, full.folder, full.files, full.limit], ['DEFERS_FULL', '/work/app/design/gui/defers', 5000, 5000]);
  // A refused note says where it stands in the request, and so which Edge it belongs to.
  const note = refusalOf('prepare', refusal('a note that is refused'), ['e_a1', 'e_c3', 'e_b2']);
  assert.deepEqual([note.code, note.at, note.noteOf, note.sent], ['INVALID_INPUT', { list: 'decisions', index: 1, field: 'note' }, 'e_c3', ['e_a1', 'e_c3', 'e_b2']]);
  assert.deepEqual([refusalOf('defers', refusal('a note that is refused'), ['e_a1', 'e_c3']).at, refusalOf('defers', refusal('a note that is refused'), ['e_a1', 'e_c3']).noteOf], [null, null],
    'a place in another list than the one that was sent names nothing');
  assert.equal(refusalOf('prepare', refusal('a note that is refused'), ['e_a1']).noteOf, null, 'nor does a place beyond what was sent');
  assert.deepEqual([refusalOf('prepare', refusal('a request that is not valid in another way')).at, refusalOf('prepare', refusal('a request that is not valid in another way')).noteOf], [null, null]);

  // A failure without a body of the server (no answer, a timeout) says only its code.
  const none = refusalOf('defers', Object.assign(new Error('fetch failed'), { code: 'NETWORK', status: 0, details: null }));
  assert.deepEqual([none.code, none.message, none.blocked.size, none.cycle, none.stale, none.sessionId, none.state, none.folder, none.written],
    ['NETWORK', 'fetch failed', 0, null, [], null, null, null, []]);
  assert.equal(refusalOf('prepare', null).code, 'ERROR');
});

test('a refusal tells the page what it learned of the Edges: gone, another revision, another status, or changed in a way to read again', () => {
  const facts = refusalFacts(refusalOf('prepare', refusal('decisions that cannot be prepared')));
  assert.deepEqual([...facts.absent], ['e_gone']);
  assert.deepEqual([...facts.seen], [['e_moved', { revision: 2 }], ['e_done', { status: 'confirmed' }]], 'a duplicate, an overlap and a cycle say nothing of the Edge itself');
  assert.deepEqual([...facts.unknown], []);
  assert.deepEqual([...facts.held], [['e_held', { id: '20261110T013000Z-1a2b3c4d', state: 'open', decision: null }]], 'the batch that holds an Edge');
  assert.deepEqual([...facts.sessions], ['20261110T013000Z-1a2b3c4d'], 'every batch the refusal names: the one that holds an Edge, the one that waits on a cycle');
  assert.deepEqual([...refusalFacts(refusalOf('abandon', refusal('a session that is closed'))).sessions], ['20261110T013000Z-1a2b3c4d']);
  const stale = refusalFacts(refusalOf('prepare', refusal('a target changed between the checks and the compile')));
  assert.deepEqual([...stale.seen], [['e_moved', { revision: 2 }], ['e_edited', { revision: 3 }]]);
  assert.deepEqual([...stale.unknown], ['e_gone'], 'no revision was told: the Edge is read again');
  const both = refusalFacts(refusalOf('defers', refusal({ code: 'REVIEW_BLOCKED', message: 'm', cycle: null, blocked: [{ edgeId: 'e_x1', reason: 'revision', revision: 1, currentRevision: 4 },
    { edgeId: 'e_x1', reason: 'status', action: 'defer', currentStatus: 'rejected' }] })));
  assert.deepEqual([...both.seen], [['e_x1', { revision: 4, status: 'rejected' }]]);
});

test('each blocked reason is said in words with what it carries, in both languages', (t) => {
  withDom(t);
  const items = Object.fromEntries(errorSample('decisions that cannot be prepared').body.error.blocked.map((item) => [item.reason, item]));
  assert.deepEqual(Object.keys(items), CONTRACT.values.blockedReasons, 'the contract\'s sample has one item of every reason');
  const text = (children) => children.flat(Infinity).map((part) => (typeof part === 'string' ? part : part.textContent)).join('');
  for (const strings of [S, KO]) {
    const W = strings.review.refused.reason;
    const words = (item, options = {}) => text(blockedWords(item, { strings, ...options }));
    assert.equal(words(items.missing), W.missing);
    assert.equal(words(items.duplicate), W.duplicate);
    assert.equal(words(items.revision), W.revision(1, 2));
    assert.match(words(items.revision), /1.*2/, 'the revision decided on and the one the model has now');
    assert.equal(words(items.status), W.status(strings.review.decision.confirm, 'confirmed'));
    assert.match(words(items.status), /confirmed/, 'the status is a model word');
    assert.equal(words({ edgeId: 'e_done', reason: 'status', action: 'defer', currentStatus: 'rejected' }), W.status(strings.review.decision.defer, 'rejected'), 'a defer names its action');
    assert.equal(words(items.overlap), `${W.overlap(strings.review.batch.states.open)} 20261110T013000Z-1a2b3c4d`, 'the batch that holds it, and its state');
    // A cycle: the way back by the keys of its Nodes, its Edges without the Edge itself, and each confirmation
    // that waits in another batch, with that batch, its state and what to do about it.
    const F = strings.review.refused;
    const states = strings.review.batch.states;
    assert.equal(words(items.cycle), `${W.cycle} PRD-003 → BIZ-001 → PRD-003 · ${F.cycleEdges} e_outbound_intake · e_outbound_intake ${W.waiting(states.needs_re_prepare)} 20261110T013000Z-1a2b3c4d. ${W.waitingDo}`);
    assert.equal(words({ edgeId: 'e_x', reason: 'cycle', cycle: { nodeIds: ['n_1', 'n_2', 'n_1'], nodeKeys: ['A-1', 'B-2', 'A-1'], edgeIds: ['e_x', 'e_b1', 'e_b2'], waiting: [] } }),
      `${W.cycle} A-1 → B-2 → A-1 · ${F.cycleEdges} e_b1 e_b2`, 'no confirmation waits: nothing is said of a batch');
    assert.equal(words({ edgeId: 'e_x', reason: 'cycle', cycle: { nodeIds: ['n_1', 'n_2', 'n_1'], edgeIds: ['e_x', 'e_b1'] } }), `${W.cycle} n_1 → n_2 → n_1 · ${F.cycleEdges} e_b1`,
      'an answer without keys names the Nodes by ID');
    assert.equal(words({ edgeId: 'e_x', reason: 'cycle', cycle: { nodeIds: [], edgeIds: ['e_x', 'e_b1', 'e_b2'] } }), `${W.cycle} ${F.cycleEdges} e_b1 e_b2`);
    assert.equal(words({ edgeId: 'e_x', reason: 'quota' }), 'quota', 'a reason this build has no words for is shown as it came');
  }
  // The batch that holds the Edge can be opened from the words.
  const opened = [];
  const link = blockedWords(items.overlap, { openBatch: (id) => opened.push(id) }).flat(Infinity).find((part) => part.localName === 'button');
  link.click();
  assert.deepEqual(opened, ['20261110T013000Z-1a2b3c4d']);
  assert.equal(blockedWords(items.overlap).flat(Infinity).some((part) => part.localName === 'button'), false, 'without a way to open it, the id is text');
  // The batch that holds a waiting confirmation opens from the words too.
  const way = blockedWords(items.cycle, { openBatch: (id) => opened.push(id) }).flat(Infinity).find((part) => part.className === 'rv-waiting');
  assert.deepEqual([way.dataset.edge, way.dataset.session], ['e_outbound_intake', '20261110T013000Z-1a2b3c4d']);
  way.querySelector('button.rv-batchlink').click();
  assert.deepEqual(opened, ['20261110T013000Z-1a2b3c4d', '20261110T013000Z-1a2b3c4d']);
});

// --- [Prepare again] ------------------------------------------------------------------------------------
test('[Prepare again] keeps the decisions whose Edge has the revision the batch saw; the changed and the vanished are left out to decide again', () => {
  const card = structuredClone(OPEN);
  card.decisions[1].current = { revision: 3, status: 'suggested' }; // e_screen_intake: prepared on revision 2
  card.decisions[2].current = null; // e_old_rule: not in the model
  assert.deepEqual(restoreParts(card), {
    kept: [{ edgeId: 'e_intake_outbound', decision: 'confirm', revision: 1, note: 'checked against the spec', from: 'PRD-001', to: 'BIZ-001', lane: 'L2-L1-depends_on' }],
    again: [{ edgeId: 'e_screen_intake', decision: 'reject', why: 'changed', revision: 2, currentRevision: 3, from: 'UX-001', to: 'PRD-001', lane: 'L3-L2-related_to' },
      { edgeId: 'e_old_rule', decision: 'reopen', why: 'gone', revision: 3, currentRevision: null, from: 'PRD-001', to: 'BIZ-001', lane: 'L2-L1-constrained_by' }],
  }, 'each with the keys of its two Nodes and its lane: what the tray names it by');
  // A note of the batch that holds a character a note cannot hold comes back without it.
  const odd = structuredClone(OPEN);
  odd.decisions[0].note = 'seen\ud800 in the\udfff spec';
  assert.equal(restoreParts(odd).kept[0].note, 'seen in the spec');
  const same = restoreParts(OPEN);
  assert.deepEqual(same.kept.map((item) => [item.edgeId, item.decision, item.revision, item.note]),
    [['e_intake_outbound', 'confirm', 1, 'checked against the spec'], ['e_screen_intake', 'reject', 2, ''], ['e_old_rule', 'reopen', 3, '']], 'the revision the batch saw, never a newer one');
  assert.deepEqual(same.again, []);
  assert.deepEqual(restoreParts({ decisions: [] }), { kept: [], again: [] });
  // What is kept is a body the server takes, with the batch it replaces.
  assert.deepEqual(bodyFaults('prepare', prepareBody(same.kept, OPEN.id)), []);
});

// --- copying a command ----------------------------------------------------------------------------------
test('a command is copied by a press; where the browser gives no clipboard the line is selected instead', async () => {
  const box = { name: 'the box of the line' };
  const written = [];
  const selected = [];
  assert.equal(await copyOrSelect(box, 'inspan apply x', { write: async (text) => { written.push(text); return true; }, select: (el) => { selected.push(el); return true; } }), 'copied');
  assert.deepEqual([written, selected], [['inspan apply x'], []], 'the text of the command, as it is; nothing is selected when the clipboard took it');
  assert.equal(await copyOrSelect(box, 'inspan apply x', { write: async () => false, select: (el) => { selected.push(el); return true; } }), 'selected');
  assert.deepEqual(selected, [box], 'the whole line is selected for the copy key');
  assert.equal(await copyOrSelect(box, 'inspan apply x', { write: async () => false, select: () => false }), 'failed');
});

// --- the card ---------------------------------------------------------------------------------------------
test('the card of an open batch: the hash with its first eight characters apart, the decisions, the two lines, what happens next and what the GUI never does', (t) => {
  withDom(t);
  for (const strings of [S, KO]) {
    const B = strings.review.batch;
    const el = sessionCard(OPEN, idle, strings);
    assert.equal(el.dataset.session, OPEN.id);
    assert.equal(el.dataset.state, 'open');
    // The state is a word; what it means is its tooltip, and a screen reader hears it after the word.
    const badge = el.querySelector('.rv-cardhead .rv-state');
    assert.equal(seen(badge), B.states.open);
    assert.equal(badge.getAttribute('title'), B.stateTitle.open);
    assert.equal(badge.textContent, `${B.states.open}: ${B.stateTitle.open}`);
    // The hash: its first eight characters are an element of their own, the rest follows, and together they are the hash.
    const hash = el.querySelector('.rv-hash');
    assert.equal(hash.querySelector('code.rv-hash8').textContent, 'fa012002');
    assert.equal(hash.querySelector('code.rv-hash8').textContent + hash.querySelector('code.rv-hashrest').textContent, OPEN.requestHash);
    assert.equal(hash.querySelector('.rv-hashnote').textContent, B.hashNote('fa012002'));
    assert.match(B.hashNote('fa012002'), /yes fa012002/, 'what the person types in the terminal');
    assert.equal(el.querySelector('.rv-cardhead code.rv-hash8').textContent, 'fa012002', 'and in the heading');
    // What happens next, and what the GUI never does.
    assert.equal(el.querySelector('.rv-next').textContent, `${B.next.open} ${B.never}`);
    assert.equal(el.querySelector('.rv-impact').textContent, B.impactCount(2));
    assert.equal(el.querySelector('.rv-conflict').textContent, B.conflict(true), 'an open card always says what a PRECONDITION_CONFLICT is and what to do then');
    assert.notEqual(B.conflict(true), B.conflict(false), 'the new batch is approved where an approval is required, and applied where none is');
    // The table: one row per decision, in the order sent.
    const rows = el.querySelectorAll('.rv-table tbody tr');
    assert.deepEqual(rows.map((row) => [row.dataset.edge, row.dataset.decision]), [['e_intake_outbound', 'confirm'], ['e_screen_intake', 'reject'], ['e_old_rule', 'reopen']]);
    const cells = rows[0].querySelectorAll('td').map((cell) => cell.textContent);
    assert.equal(cells[0], 'e_intake_outboundop_r001', 'the Edge and its operation');
    assert.equal(cells[1], 'L2 PRD-001 Return intake');
    assert.equal(cells[2], 'depends_on');
    assert.equal(cells[3], 'L1 BIZ-001 Outbound flow');
    // The status before and after: the model's words with an arrow on screen, one sentence for a screen reader.
    const change = rows[0].querySelectorAll('td')[4];
    assert.equal(seen(change), `${strings.review.decision.confirm} suggested → confirmed`);
    assert.equal(spoken(change), `${strings.review.decision.confirm} ${strings === KO ? '제안됨에서 확정됨으로 바뀜' : 'suggested becomes confirmed'}`);
    assert.equal(cells[5], 'checked against the spec');
    assert.equal(cells[6], B.table.same);
    assert.equal(rows[1].querySelectorAll('td')[5].textContent, '', 'no note');
    assert.equal(seen(rows[2].querySelectorAll('td')[4]), `${strings.review.decision.reopen} rejected → suggested`);
    assert.equal(spoken(rows[2].querySelectorAll('td')[4]), `${strings.review.decision.reopen} ${strings === KO ? '거절됨에서 제안됨으로 바뀜' : 'rejected becomes suggested'}`,
      'a sentence of the language, not the model\'s words with a particle between them');
    assert.deepEqual(el.querySelectorAll('.rv-table thead th').map((th) => th.textContent), [B.table.edge, B.table.from, B.table.type, B.table.to, B.table.status, B.table.note, B.table.now]);
    // The lines are the server's text, character for character: first the one line (approve and apply, with no
    // placeholder), then the two steps in a closed <details>, the placeholder marked inside the approve line.
    assert.deepEqual(el.querySelectorAll('.rv-cmdtext').map((code) => code.textContent), [OPEN.commands.run, OPEN.commands.approve, OPEN.commands.apply]);
    assert.deepEqual(el.querySelectorAll('.rv-cmdlabel').map((label) => label.textContent), [B.run, B.approve, B.apply]);
    assert.ok(OPEN.commands.run.endsWith(' --approve --project /work/app') && !OPEN.commands.run.includes('<name>'));
    assert.equal(el.querySelector('.rv-runnote').textContent, B.runNote('fa012002'));
    const steps = el.querySelector('details.rv-steps');
    assert.equal(steps.getAttribute('open'), null, 'the two steps wait closed');
    assert.equal(steps.querySelector('summary').textContent, B.steps);
    assert.equal(steps.querySelector('.rv-stepsnote').textContent, B.stepsNote);
    assert.deepEqual(steps.querySelectorAll('.rv-cmdtext').map((code) => code.textContent), [OPEN.commands.approve, OPEN.commands.apply]);
    assert.deepEqual(el.querySelectorAll('mark.rv-placeholder').map((mark) => mark.textContent), ['<name>']);
    assert.equal(steps.querySelector('.rv-placenote').textContent, B.placeholder('<name>', 'fa012002'));
    assert.equal(el.querySelectorAll('button.rv-copy').length, 3);
    // What the card offers: prepare again, abandon. Nothing that approves or applies.
    assert.deepEqual(el.querySelectorAll('.rv-cardactions button').map((button) => button.textContent), [B.prepareAgain, B.abandon]);
    const labels = el.querySelectorAll('button').map((button) => button.textContent);
    assert.deepEqual(labels, [B.back, B.copy, B.copy, B.copy, B.prepareAgain, B.abandon], 'every button of the card');
    assert.equal(el.querySelector('input'), null, 'no field of any kind: nothing to type an approval into');
    assert.equal(el.querySelector('textarea'), null);
    assert.equal(el.querySelector('select'), null);
    assert.equal(el.querySelector('form'), null);
  }
});

test('the card shows the approval requirement as it came: every rule with its reason, its message and what it names, and the effective mode', (t) => {
  withDom(t);
  const B = S.review.batch;
  const el = sessionCard(OPEN, idle);
  const box = el.querySelector('.rv-approval');
  assert.equal(box.querySelector('.rv-required').textContent, B.required);
  assert.equal(box.querySelector('.rv-mode').textContent, `${B.mode} balanced · ${B.layerModes} L1 balanced, L2 balanced, L3 balanced`);
  const rules = box.querySelectorAll('.rv-rules li');
  assert.deepEqual(rules.map((rule) => rule.querySelector('.rv-rule').textContent),
    ['balanced_review · confirmed_relationship', 'balanced_review · non_draft_node', 'balanced_review · relationship_update']);
  assert.deepEqual(rules.map((rule) => rule.querySelector('.rv-rulemsg').textContent), OPEN.approvalRequirement.requiredBy.map((rule) => rule.message), 'Core\'s own sentence, unchanged');
  assert.deepEqual(rules.map((rule) => rule.querySelectorAll('.rv-rulemore').map((more) => more.textContent)),
    [['operationIds: op_r001'], ['nodeIds: n_biz_outbound'], ['operationIds: op_r001, op_r002, op_r003']]);
  assert.equal(box.querySelector('.rv-noapproval'), null);

  // Every kind of rule Core can give stands on the card with all it carries; none is left out or reworded.
  const requiredBy = [
    { rule: 'supervised', message: 'Supervised: every change needs an approval' },
    { rule: 'explicit_operation', operationTypes: ['edge.confirm', 'edge.update'], operationIds: ['op_r001'], message: 'Config: these operation types always need an approval' },
    { rule: 'risk', risks: ['destructive'], message: 'Risk flag: destructive' },
    { rule: 'layer_mode', layers: ['L1'], message: 'L1 is supervised' },
    { rule: 'balanced_review', reason: 'lifecycle_change', nodeIds: ['n_a', 'n_b'], message: 'Balanced: changes a lifecycle' },
    { rule: 'rule_of_tomorrow', message: 'A rule this page has never heard of', somethingNew: ['x_1'] },
  ];
  const card = like(OPEN, { approvalRequirement: { ...OPEN.approvalRequirement, effectiveMode: 'supervised', layerModes: { L1: 'supervised', L2: 'balanced', L3: 'autonomous' }, requiredBy } });
  const other = sessionCard(card, idle).querySelector('.rv-approval');
  assert.equal(other.querySelector('.rv-mode').textContent, `${B.mode} supervised · ${B.layerModes} L1 supervised, L2 balanced, L3 autonomous`, 'the mode of every layer the batch touches');
  const lines = other.querySelectorAll('.rv-rules li');
  assert.equal(lines.length, requiredBy.length);
  assert.deepEqual(lines.map((rule) => rule.querySelector('.rv-rule').textContent),
    ['supervised', 'explicit_operation', 'risk', 'layer_mode', 'balanced_review · lifecycle_change', 'rule_of_tomorrow']);
  assert.deepEqual(lines.map((rule) => rule.querySelector('.rv-rulemsg').textContent), requiredBy.map((rule) => rule.message));
  assert.deepEqual(lines.map((rule) => rule.querySelectorAll('.rv-rulemore').map((more) => more.textContent)),
    [[], ['operationTypes: edge.confirm, edge.update', 'operationIds: op_r001'], ['risks: destructive'], ['layers: L1'], ['nodeIds: n_a, n_b'], ['somethingNew: x_1']]);
  // A long list of a rule is its name with the count; the items are there, folded away until they are asked for.
  const nodeIds = Array.from({ length: 300 }, (_, at) => `n_${String(at).padStart(4, '0')}_0123456789abcdef0123456789`);
  for (const strings of [S, KO]) {
    const long = sessionCard(like(OPEN, { approvalRequirement: { ...OPEN.approvalRequirement, requiredBy: [
      { rule: 'balanced_review', reason: 'impact_review', nodeIds, operationIds: ['op_r001', 'op_r002', 'op_r003'], message: 'Balanced: the change reaches approved Nodes' },
      { rule: 'balanced_review', reason: 'non_draft_node', nodeIds: nodeIds.slice(0, RULE_ITEMS), message: 'five' },
      { rule: 'balanced_review', reason: 'lifecycle_change', nodeIds: nodeIds.slice(0, RULE_ITEMS + 1), message: 'six' }] } }), idle, strings).querySelector('.rv-approval');
    const [many, three] = long.querySelectorAll('.rv-rules li')[0].querySelectorAll('.rv-rulemore');
    const fold = many.querySelector('details');
    assert.equal(fold.getAttribute('open'), null, 'closed until the viewer opens it');
    assert.equal(fold.querySelector('summary').textContent, strings.review.showAll(300));
    assert.equal(many.textContent.startsWith('nodeIds: 300 '), true, 'the name of the list and how many it holds');
    assert.deepEqual(fold.querySelectorAll('code').map((code) => code.textContent), nodeIds, 'every ID is on the card, inside the fold');
    assert.deepEqual(many.querySelectorAll('code').filter((code) => !fold.contains(code)), [], 'and none of them outside it');
    assert.deepEqual([three.textContent, three.querySelector('details')], ['operationIds: op_r001, op_r002, op_r003', null], 'a short list stands in its line as before');
    const [five, six] = [1, 2].map((at) => long.querySelectorAll('.rv-rules li')[at].querySelector('.rv-rulemore'));
    assert.deepEqual([five.querySelector('details'), five.querySelectorAll('code').length], [null, RULE_ITEMS]);
    assert.deepEqual([six.querySelector('details').querySelectorAll('code').length, six.textContent.startsWith(`nodeIds: ${RULE_ITEMS + 1} `)], [RULE_ITEMS + 1, true]);
  }
  // A requirement that is not the shape this page knows draws what it can and does not fail.
  for (const approvalRequirement of [null, {}, { requiredBy: 'all' }, { layerModes: null, requiredBy: [null, 'x', { rule: 'r' }] }]) {
    const odd = sessionCard(like(OPEN, { approvalRequirement }), idle).querySelector('.rv-approval');
    assert.equal(odd.querySelector('.rv-required').textContent, B.required, 'whether one is required is the server\'s own field');
  }
});

test('a batch that needs no approval has one line to copy, and the card says how a project makes Edge confirmations ask for one', (t) => {
  withDom(t);
  for (const strings of [S, KO]) {
    const B = strings.review.batch;
    const card = like(APPLIED, { state: 'open', canPrepareAgain: true, canAbandon: true, notes: ['precondition_conflict', 'no_approval_required'] });
    const el = sessionCard(card, idle, strings);
    assert.deepEqual(el.querySelectorAll('.rv-cmdtext').map((code) => code.textContent), [APPLIED.commands.apply], 'the apply line alone');
    assert.equal(APPLIED.commands.run, APPLIED.commands.apply, 'the one line is the plain apply line');
    assert.deepEqual(el.querySelectorAll('.rv-cmdlabel').map((label) => label.textContent), [B.applyOnly]);
    assert.equal(el.querySelector('details.rv-steps'), null, 'no steps to split');
    assert.equal(el.querySelector('.rv-runnote'), null);
    assert.equal(el.querySelector('mark.rv-placeholder'), null);
    assert.equal(el.querySelector('.rv-placenote'), null);
    assert.equal(el.querySelector('.rv-hashnote'), null, 'nothing is typed in a terminal');
    assert.equal(el.querySelector('.rv-required').textContent, B.notRequired);
    assert.equal(el.querySelector('.rv-mode').textContent, `${B.mode} autonomous · ${B.layerModes} L1 autonomous, L2 autonomous`);
    assert.equal(el.querySelector('.rv-rules'), null);
    assert.equal(el.querySelector('.rv-noapproval').textContent, B.noApproval('approval.requiresExplicitApprovalForOperations', 'edge.confirm, edge.update'));
    assert.match(el.querySelector('.rv-noapproval').textContent, /approval\.requiresExplicitApprovalForOperations/, 'the Config key');
    assert.match(el.querySelector('.rv-noapproval').textContent, /edge\.confirm, edge\.update/, 'and the operation types to list there');
    assert.equal(el.querySelector('.rv-next').textContent, `${B.next.openNoApproval} ${B.never}`);
  }
});

test('the card of each state: what it says comes next, and what it still offers', (t) => {
  withDom(t);
  const B = S.review.batch;
  const actions = (card, view = idle) => sessionCard(card, view).querySelectorAll('.rv-cardactions button').map((button) => button.textContent);
  const cards = {
    open: OPEN,
    needs_re_prepare: like(OPEN, { state: 'needs_re_prepare', notes: [] }),
    applied: APPLIED,
    abandoned: ABANDONED,
    superseded: REPLACED,
  };
  assert.deepEqual(Object.keys(cards), CONTRACT.values.sessionStates);
  for (const [state, card] of Object.entries(cards)) {
    assert.equal(card.state, state);
    const el = sessionCard(card, idle);
    assert.equal(seen(el.querySelector('.rv-cardhead .rv-state')), B.states[state]);
    assert.equal(el.querySelector('.rv-cardhead .rv-state').getAttribute('title'), B.stateTitle[state]);
    assert.equal(el.querySelector('.rv-cardhead .rv-state').dataset.state, state);
    assert.equal(el.querySelector('.rv-next').textContent, state === 'open' ? `${B.next.open} ${B.never}`
      : state === 'abandoned' ? B.next.abandoned(card.counts.confirm + card.counts.reject, card.counts.reopen) : B.next[state]);
    assert.deepEqual(actions(card), card.canPrepareAgain ? [B.prepareAgain, B.abandon] : [], state);
    assert.equal(Boolean(el.querySelector('.rv-conflict')), state === 'open', 'the conflict note stands on an open card');
    assert.equal(el.querySelectorAll('.rv-table thead th').length, HOLDING_STATES.includes(state) ? 7 : 6, 'what the Edge is now is said while the batch holds it');
  }
  assert.deepEqual([OPEN.canPrepareAgain, cards.needs_re_prepare.canPrepareAgain, APPLIED.canPrepareAgain, ABANDONED.canPrepareAgain, REPLACED.canPrepareAgain], [true, true, false, false, false]);
  // An abandoned batch says when; a replaced one names the batch that took its place, a replacing one the batch it replaced.
  const abandoned = sessionCard(ABANDONED, idle);
  assert.ok(abandoned.querySelector('.rv-cardhead').textContent.includes(B.abandonedAt('')), 'when it was abandoned');
  const opened = [];
  const replaced = sessionCard(REPLACED, { ...idle, onOpen: (id) => opened.push(id) });
  assert.equal(replaced.querySelector('.rv-replacedby').textContent, `${B.supersededBy} ${REPLACED.supersededBy}`);
  replaced.querySelector('.rv-replacedby button').click();
  const applied = sessionCard(APPLIED, { ...idle, onOpen: (id) => opened.push(id) });
  assert.equal(applied.querySelector('.rv-replaces').textContent, `${B.supersedes} ${APPLIED.supersedes}`);
  applied.querySelector('.rv-replaces button').click();
  assert.deepEqual(opened, [REPLACED.supersededBy, APPLIED.supersedes]);
  // While a batch holds its Edges a row says when its Edge changed or went: such a decision is left out by [Prepare again].
  const moved = structuredClone(cards.needs_re_prepare);
  moved.decisions[1].current = { revision: 5, status: 'suggested' };
  moved.decisions[2].current = null;
  const now = sessionCard(moved, idle).querySelectorAll('.rv-table tbody tr').map((row) => row.querySelectorAll('td')[6]);
  assert.deepEqual(now.map((cell) => cell.textContent), [B.table.same, B.table.changed(2, 5), B.table.gone]);
  assert.deepEqual(now.map((cell) => cell.querySelector('span').className.split(' ').pop()), ['rv-rowsame', 'rv-rowchanged', 'rv-rowgone']);
  // On a server started with --read-only (or one that knows no such mode) the card is read as it is, and offers nothing that writes.
  // Only the first was started with an option to leave out: a server that knows no such mode is not told to start without --read-only.
  for (const edit of [false, undefined]) {
    const off = sessionCard(OPEN, { ...idle, edit });
    assert.deepEqual(off.querySelectorAll('.rv-cardactions button'), []);
    assert.equal(off.querySelector('.rv-cardeditoff')?.textContent ?? null, edit === false ? B.editOff : null, `edit ${edit}`);
    assert.equal(off.querySelectorAll('button.rv-copy').length, 3, 'the lines of an open batch can still be copied');
  }
  assert.equal(sessionCard(APPLIED, { ...idle, edit: false }).querySelector('.rv-cardactions'), null, 'a closed batch offers nothing in either mode');
});

test('the lines to copy are the lines of an open batch only; a batch that is closed says what is true of its files, and one that needs re-prepare what inspan apply does with it', (t) => {
  withDom(t);
  const cards = { open: OPEN, needs_re_prepare: like(OPEN, { state: 'needs_re_prepare', notes: [] }), applied: APPLIED, abandoned: ABANDONED, superseded: REPLACED };
  assert.deepEqual(Object.keys(cards), CONTRACT.values.sessionStates);
  for (const strings of [S, KO]) {
    const W = strings.review.batch;
    for (const [state, card] of Object.entries(cards)) {
      for (const edit of [true, false]) {
        const el = sessionCard(card, { ...idle, edit }, strings);
        const open = state === 'open';
        const where = `${state}, edit ${edit}`;
        assert.equal(Boolean(el.querySelector('.rv-cmds')), open, where);
        assert.equal(el.querySelectorAll('button.rv-copy').length, open ? 3 : 0, where);
        assert.equal(el.querySelectorAll('.rv-cmd').length, open ? 3 : 0, `${where}: no line of a command`);
        for (const line of [card.commands.run, card.commands.approve, card.commands.apply]) if (line) assert.equal(el.textContent.includes(line), open, `${where}: ${line}`);
        assert.equal(Boolean(el.querySelector('.rv-hashnote')), open, `${where}: the sentence about "yes <hash8>"`);
        assert.equal(el.textContent.includes(`yes ${card.hash8}`), open, where);
        assert.equal(Boolean(el.querySelector('.rv-placenote')), open, where);
        // A batch that was abandoned or replaced: one sentence instead, with the folder as text.
        const closed = el.querySelector('.rv-closednote');
        if (['abandoned', 'superseded'].includes(state)) {
          assert.equal(closed.textContent, `${W.closed.files} ${card.folder}. ${W.closed.lines}`, where);
          assert.equal(closed.querySelector('code.path').textContent, card.folder);
          assert.equal(closed.getAttribute('role'), 'note');
        } else assert.equal(closed, null, where);
        if (state === 'needs_re_prepare') {
          assert.equal(el.querySelector('.rv-next').textContent, W.next.needs_re_prepare);
          assert.ok(W.next.needs_re_prepare.includes('inspan apply') && W.next.needs_re_prepare.includes(`[${W.prepareAgain}]`), 'inspan apply refuses it; what to do');
          assert.equal(el.querySelector('.rv-cardeditoff') ? el.querySelector('.rv-cardeditoff').textContent : null, edit ? null : W.editOff, 'with --read-only: how to get [Prepare again]');
          assert.match(W.editOff, /--read-only.*inspan gui.*--read-only/);
        }
      }
    }
    assert.equal(sessionCard(REPLACED, idle, strings).querySelector('.rv-replacedby button.rv-batchlink code').textContent, REPLACED.supersededBy, 'the replaced card names the batch that replaced it, as a link');
  }
  // What the one sentence says, and what the titles of the two closed states say with it.
  assert.match(S.review.batch.closed.files, /still in its folder/);
  assert.match(S.review.batch.closed.lines, /no longer offers/);
  assert.match(S.review.batch.closed.lines, /approval made from those files in a terminal could still be applied/);
  for (const state of ['abandoned', 'superseded']) assert.match(S.review.batch.stateTitle[state], /files are still in its folder/);
  // The list of batches offers no line either.
  for (const card of Object.values(cards)) {
    const { approvalRequirement, decisions, ...item } = card;
    const line = sessionItem(item, { onOpen() {} });
    assert.equal(line.querySelectorAll('button.rv-copy').length, 0);
    for (const text of [card.commands.run, card.commands.approve, card.commands.apply]) if (text) assert.equal(line.textContent.includes(text), false);
    assert.equal(line.querySelectorAll('.rv-cmd').length, 0);
  }
});

test('the card says what happened to the Edges of an abandoned batch, each kind counted apart, and its conflict note ends by what the batch needs next', (t) => {
  withDom(t);
  for (const strings of [S, KO]) {
    const B = strings.review.batch;
    const mixed = sessionCard(like(ABANDONED, { counts: { confirm: 1, reject: 1, reopen: 3 } }), idle, strings);
    assert.equal(mixed.querySelector('.rv-next').textContent, B.next.abandoned(2, 3), 'two suggested Edges are back in the queue, three reopened ones stay rejected');
    assert.equal(sessionCard(like(ABANDONED, { counts: { confirm: 0, reject: 0, reopen: 2 } }), idle, strings).querySelector('.rv-next').textContent, B.next.abandoned(0, 2));
    assert.equal(sessionCard(OPEN, idle, strings).querySelector('.rv-conflict').textContent, B.conflict(true));
    const free = sessionCard(like(OPEN, { approvalRequired: false, commands: like(OPEN.commands, { approve: null }) }), idle, strings);
    assert.equal(free.querySelector('.rv-conflict').textContent, B.conflict(false), 'no approval is needed: the new batch is applied, not approved');
  }
});

test('[Abandon] asks first; while a request is on its way the card\'s buttons wait', (t) => {
  withDom(t);
  const B = S.review.batch;
  const calls = [];
  const view = { ...idle, onArm: (on) => calls.push(['arm', on]), onAbandon: () => calls.push(['abandon']), onAgain: () => calls.push(['again']), onBack: () => calls.push(['back']) };
  const plain = sessionCard(OPEN, view);
  assert.equal(plain.querySelector('.rv-abandonask'), null);
  plain.querySelector('button.rv-abandon').click();
  assert.deepEqual(calls.splice(0), [['arm', true]], 'the first press only asks');
  const armed = sessionCard(OPEN, { ...view, armed: true });
  assert.equal(armed.querySelector('.rv-abandonask').textContent, B.abandonAsk(2, 1), 'the two suggested Edges return to the queue, the reopened one stays rejected');
  assert.deepEqual(armed.querySelectorAll('.rv-cardactions button').map((button) => button.textContent), [B.prepareAgain, B.abandonYes, B.abandonNo]);
  armed.querySelector('button.rv-abandonno').click();
  armed.querySelector('button.rv-abandonyes').click();
  armed.querySelector('button.rv-again').click();
  armed.querySelector('button.rv-cardback').click();
  assert.deepEqual(calls.splice(0), [['arm', false], ['abandon'], ['again'], ['back']]);
  const busy = sessionCard(OPEN, { ...view, armed: true, posting: 'abandon' });
  const buttons = busy.querySelectorAll('.rv-cardactions button');
  assert.deepEqual(buttons.map((button) => [button.getAttribute('aria-disabled'), button.disabled]), [['true', false], ['true', false], ['true', false]], 'they keep the keyboard');
  assert.equal(busy.querySelector('button.rv-abandonyes').textContent, B.abandoning);
  assert.equal(busy.querySelector('button.rv-abandonyes').getAttribute('aria-busy'), 'true');
  for (const button of buttons) button.click();
  assert.deepEqual(calls, [], 'a press while the request is on its way does nothing');
  const other = sessionCard(OPEN, { ...view, posting: 'prepare' });
  for (const button of other.querySelectorAll('.rv-cardactions button')) button.click();
  assert.deepEqual(calls, [], 'nor while another request of the tab is');
  const notice = sessionCard(OPEN, { ...view, notice: ['the batch was not abandoned'] }).querySelector('.rv-cardnotice');
  assert.equal(notice.textContent, 'the batch was not abandoned');
  assert.equal(notice.getAttribute('role'), 'alert');
  assert.equal(notice.dataset.code, undefined, 'not one of the page\'s error boxes: the page\'s recovery does not read it again');
});

test('code, paths, notes and titles on the card are text, never markup; a command with a quote says that it is one line for a POSIX shell', (t) => {
  const dom = withDom(t);
  const evil = '<img src=x onerror=alert(1)>';
  const card = structuredClone(OPEN);
  card.folder = `/work/a<b>c/${evil}`;
  card.decisions[0].note = `<script>alert(1)</script> ${evil}`;
  card.decisions[0].from.title = evil;
  card.decisions[0].to.key = '<b>BIZ</b>';
  card.approvalRequirement.requiredBy[0].message = evil;
  card.commands.approve = `inspan approve '/work/it'"'"'s here/prepared.json' --out '/work/it'"'"'s here/approval.json' --by <name>`;
  card.commands.apply = `inspan apply '/work/it'"'"'s here/prepared.json' --approval '/work/it'"'"'s here/approval.json' --project '/work/it'"'"'s here'`;
  card.commands.run = `inspan apply '/work/it'"'"'s here/prepared.json' --approve --project '/work/it'"'"'s here'`;
  const el = sessionCard(card, idle);
  dom.document.body.append(el);
  for (const tag of ['img', 'script', 'b', 'a', 'iframe']) assert.equal(el.querySelector(tag), null, tag);
  assert.equal(el.querySelector('.rv-cardfacts code.path').textContent, card.folder);
  assert.equal(el.querySelector('.rv-cardnote').textContent, card.decisions[0].note);
  assert.equal(el.querySelector('.rv-rulemsg').textContent, evil);
  assert.ok(el.querySelector('.rv-table tbody tr').textContent.includes(evil));
  assert.deepEqual(el.querySelectorAll('.rv-cmdtext').map((code) => code.textContent), [card.commands.run, card.commands.approve, card.commands.apply], 'quotes and all');
  assert.equal(el.querySelector('.rv-quotes').textContent, S.review.batch.quotes);
  assert.equal(sessionCard(OPEN, idle).querySelector('.rv-quotes'), null, 'only when a line has a quote');
  // A hash that does not start with its hash8 (a record that says little) shows the eight characters alone.
  assert.deepEqual(hashParts({ requestHash: null, hash8: 'fa012002' }).map((part) => part.textContent), ['fa012002']);
  assert.deepEqual(hashParts({ requestHash: 'x'.repeat(64), hash8: 'fa012002' }).map((part) => part.textContent), ['fa012002']);
});

test('the copy button of a line hands over that line, its box and the place that says what happened', (t) => {
  withDom(t);
  const copies = [];
  const el = sessionCard(OPEN, { ...idle, onCopy: (box, text, said) => copies.push({ box, text, said }) });
  const [run, approve, apply] = el.querySelectorAll('button.rv-copy');
  run.click();
  approve.click();
  apply.click();
  assert.deepEqual(copies.map((copy) => copy.text), [OPEN.commands.run, OPEN.commands.approve, OPEN.commands.apply], 'the server\'s lines; the approve step keeps its placeholder: the person fills in the name');
  assert.deepEqual(copies.map((copy) => copy.box.textContent), [OPEN.commands.run, OPEN.commands.approve, OPEN.commands.apply], 'the box that is selected when there is no clipboard holds the same text');
  assert.deepEqual(copies.map((copy) => copy.said.getAttribute('role')), ['status', 'status', 'status']);
  assert.equal(new Set(copies.map((copy) => copy.said)).size, 3);
});

test('a batch in the list of batches: its state, when it was prepared, its hash8, what it decides, whether it needs an approval', (t) => {
  withDom(t);
  const opened = [];
  const items = sample('sessions', 'sessions of every state, the ones that hold Edges first').result.items;
  assert.deepEqual(items.map((item) => item.state), CONTRACT.values.sessionStates, 'the sample has one batch of every state');
  for (const strings of [S, KO]) {
    const B = strings.review.batch;
    for (const item of items) {
      const line = sessionItem(item, { strings, onOpen: (id) => opened.push(id) });
      const button = line.querySelector('button.rv-session');
      assert.equal(button.dataset.session, item.id);
      assert.equal(button.getAttribute('tabindex'), '-1', 'the list gives one of them the stop');
      assert.equal(seen(button.querySelector('.rv-state')), B.states[item.state]);
      assert.equal(button.querySelector('.rv-state').getAttribute('title'), B.stateTitle[item.state], 'what the state means, in the list too');
      assert.equal(button.querySelector('.rv-state .sr-only').textContent, `: ${B.stateTitle[item.state]}`);
      assert.equal(button.querySelector('.rv-hash8').textContent, item.hash8);
      assert.equal(button.querySelector('.rv-sesscounts').textContent, B.counts(item.counts.confirm, item.counts.reject, item.counts.reopen));
      assert.equal(button.querySelector('.rv-sessapproval').textContent, item.approvalRequired ? B.required : B.notRequired);
      button.click();
    }
  }
  assert.deepEqual(opened, [...items, ...items].map((item) => item.id));
  assert.equal(stateBadge('frozen').textContent, 'frozen', 'a state this build has no word for is shown as it came');
  assert.ok(stateBadge('frozen').className.includes('rv-state-other'));
});

// === the screen against the stand-in server ============================================================
// (trayOf, entriesOf, countOf, gets, kinds, cardOn and press are the stand-ins' own: review-standin.mjs.)

// --- the mode ---------------------------------------------------------------------------------------------
for (const [name, project] of [['a server that says nothing of an edit mode', PROJECT], ['a server started with --read-only', { ...PROJECT, edit: false }]]) {
  test(`on ${name} the tab keeps a draft as before, and no request that writes is ever sent`, async (t) => {
    const world = model();
    const batch = prepareIn(world, { decisions: [{ edgeId: 'e_d4', decision: 'confirm', revision: 1 }] });
    const ui = await opened(t, { world, project, storage: memory(draftOf(['e_a1', 'confirm'], ['e_c3', 'defer'])) });
    const { prepare, save, why } = trayOf(ui);
    assert.equal(prepare.disabled, true);
    assert.equal(save.disabled, true);
    assert.equal(why.textContent, project.edit === false ? S.review.prepareEditOff : S.review.prepareUnavailable);
    await prepare.click();
    await save.click();
    await ui.screen.prepareBatch();
    await ui.screen.sendDefers();
    await ui.toggle('e_b2', 'reject').click();
    assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm'], ['e_c3', 'defer'], ['e_b2', 'reject']], 'decisions are drafted as before');
    // A batch somebody prepared on a server with the review writes is read as it is; its card offers nothing that writes.
    ui.screen.openRoute(['batch', batch.id]);
    await ui.server.flush();
    assert.equal(cardOn(ui).dataset.session, batch.id);
    assert.deepEqual(cardOn(ui).querySelectorAll('.rv-cardactions button'), []);
    // How to get the writes is said on a server started with --read-only only, never on one that knows no such mode.
    const readOnly = project.edit === false;
    assert.equal(cardOn(ui).querySelector('.rv-cardeditoff')?.textContent ?? null, readOnly ? S.review.batch.editOff : null);
    ui.screen.armed = true;
    await ui.screen.abandonBatch();
    ui.screen.prepareAgain();
    // A lane deferred as a whole is a matter of the draft, which this mode has.
    ui.screen.openRoute(['pair', 'L3-L2', 'related_to']);
    await ui.server.flush();
    const whole = ui.root.querySelector('button.rv-deferlane').click();
    await ui.server.flush();
    await whole;
    assert.deepEqual(kinds(ui.storage).filter(([, decision]) => decision === 'defer'), [['e_c3', 'defer'], ['e_f6', 'defer'], ['e_e5', 'defer']]);
    await trayOf(ui).save.click();
    ui.screen.openRoute(['view', 'deferred']);
    await ui.server.flush();
    assert.equal(ui.text('.rv-list'), S.review.empty.deferred + (readOnly ? S.review.deferredNoteOff : ''), 'and nothing was recorded');
    assert.deepEqual(ui.server.posts(), []);
    assert.ok(ui.server.calls.length > 5 && ui.server.calls.every((call) => call.method === 'GET'), 'every request of the tab was a read');
    assert.equal(stored(ui.storage).length, 5, 'the draft is as the viewer left it');
  });
}

// --- [Prepare batch] --------------------------------------------------------------------------------------
test('[Prepare batch] sends the batch once: the confirms, rejects and reopens with the revisions seen and their notes, no defer; a second press while it is on its way does nothing', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'seen in the spec'], ['e_c3', 'reject', 1, '  '], ['e_b2', 'defer', 1, 'later'], ['e_r1', 'reopen'],
    ['e_zz', 'confirm'])) });
  const { prepare, save, why } = trayOf(ui);
  assert.equal(prepare.disabled, false);
  assert.equal(why.textContent, S.review.prepareWhy.ready(3), 'the Edge that is not in the model any more is not counted');
  assert.deepEqual(ui.server.posts(), [], 'nothing is sent before the press');
  const summaries = gets(ui, '/api/review/summary').length;
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  const [post] = ui.server.posts();
  assert.deepEqual([post.method, post.path, post.params], ['POST', '/api/review/sessions', null]);
  assert.deepEqual(post.body, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'seen in the spec' }, { edgeId: 'e_c3', decision: 'reject', revision: 1, note: null },
    { edgeId: 'e_r1', decision: 'reopen', revision: 1, note: null }] }, 'no defer, no Edge that left the queue, and no batch to replace');

  // While it is on its way: the button waits where it is and says so; nothing else of the tab is sent.
  assert.equal(prepare.disabled, false, 'not switched off: the keyboard stays on it');
  assert.equal(prepare.getAttribute('aria-disabled'), 'true');
  assert.equal(prepare.getAttribute('aria-busy'), 'true');
  assert.equal(prepare.textContent, S.review.preparing);
  assert.equal(why.textContent, S.review.prepareWhy.sending);
  assert.equal(save.getAttribute('aria-disabled'), 'true');
  assert.equal(save.getAttribute('aria-busy'), null, 'it is the other request that is on its way');
  assert.ok(focusOn(prepare));
  await prepare.click();
  await save.click();
  await ui.screen.prepareBatch();
  await ui.screen.sendDefers();
  assert.equal(ui.server.posts().length, 1, 'one request at a time');

  await ui.server.flush();
  await pressed;
  const batch = ui.world.sessions[0];
  // Exactly that batch's Edges left the draft; the defer and the decision on the vanished Edge stay.
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer'], ['e_zz', 'confirm']]);
  // The card of the batch is shown, at its own address, from the answer of the request.
  assert.equal(ui.nav.hash, `#review/batch/${batch.id}`);
  assert.equal(ui.nav.pushed.at(-1), `#review/batch/${batch.id}`, 'a new entry of the history: Back returns to the queue');
  assert.equal(cardOn(ui).dataset.session, batch.id);
  assert.equal(ui.root.querySelector('.rv-card').hidden, false);
  assert.equal(ui.root.querySelector('.rv-list').hidden, true);
  assert.equal(ui.root.classList.contains('rv-wide'), true, 'the card takes the room of the evidence');
  assert.equal(gets(ui, '/api/review/sessions').length, 0, 'the card is the answer of the POST: it is not read a second time');
  assert.ok(focusOn(ui.root.querySelector('.rv-card')), 'the keyboard goes to what the press led to');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.prepared(batch.hash8), 'info']);
  // The summary is read again at once: the tab's number and the counts of the lists.
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1);
  assert.deepEqual([countOf(ui, 'queue'), countOf(ui, 'batched'), countOf(ui, 'rejected')], ['4', '3', '0']);
  assert.equal(ui.tab.querySelector('.rv-badge').textContent, '4');
  // The buttons are themselves again; what is left is no batch.
  assert.equal(prepare.getAttribute('aria-disabled'), null);
  assert.equal(prepare.textContent, S.review.prepare);
  assert.equal(prepare.disabled, true);
  assert.equal(why.textContent, S.review.prepareWhy.defersOnly);
  assert.equal(save.disabled, false);
  assert.equal(ui.server.posts().length, 1);

  // The batches and the lists are read again when they are shown: never from an answer of before the POST.
  const finds = gets(ui, '/api/find').length;
  await cardOn(ui).querySelector('button.rv-cardback').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.deepEqual(gets(ui, '/api/review/sessions').map((call) => [call.path, call.params]), [['/api/review/sessions', { limit: 50, offset: 0 }]]);
  assert.deepEqual(gets(ui, '/api/find').at(-1).params, { kind: 'suggested_edges', view: 'batched', limit: 50, offset: 0 });
  assert.deepEqual(ui.ids(), ['e_a1', 'e_c3', 'e_r1']);
  await entriesOf(ui).queue.click();
  await ui.server.flush();
  assert.equal(gets(ui, '/api/find').length, finds + 2, 'the lane that was on screen before the POST is asked for again');
  assert.deepEqual(ui.ids(), ['e_b2'], 'without the Edges the batch holds');
  assert.deepEqual(ui.pressed('e_b2'), ['defer']);
});

test('a decision made while [Prepare batch] is on its way stays in the draft for the next batch, and the keyboard goes to the card all the same', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'])) });
  const { prepare, why } = trayOf(ui);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  await ui.toggle('e_b2', 'reject').click();
  assert.ok(focusOn(prepare));
  await ui.server.flush();
  await pressed;
  assert.deepEqual(ui.server.posts().map((call) => call.body.decisions.map((item) => item.edgeId)), [['e_a1']]);
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'reject']], 'what the request did not take is not taken out');
  assert.deepEqual([prepare.disabled, why.textContent], [false, S.review.prepareWhy.ready(1)], 'the button has something to send, so it is not switched off');
  assert.equal(cardOn(ui).dataset.session, ui.world.sessions[0].id);
  assert.ok(focusOn(ui.root.querySelector('.rv-card')), 'the card is what the press led to');
});

test('[Prepare batch] on screen: off with its reason for an empty draft, defers alone, more than a batch holds, a decision to check again and a model that cannot be prepared', async (t) => {
  const world = model();
  world.batchMax = 2;
  const ui = await opened(t, { project: EDIT, world });
  const { prepare, why } = trayOf(ui);
  const W = S.review.prepareWhy;
  assert.deepEqual([prepare.disabled, why.textContent], [true, W.none]);
  await ui.toggle('e_c3', 'defer').click();
  assert.deepEqual([prepare.disabled, why.textContent], [true, W.defersOnly]);
  await ui.toggle('e_a1', 'confirm').click();
  assert.deepEqual([prepare.disabled, why.textContent], [false, W.ready(1)]);
  await ui.toggle('e_b2', 'reject').click();
  assert.deepEqual([prepare.disabled, why.textContent], [false, W.ready(2)], 'as many as the server takes in one batch');
  await ui.toggle('e_c3', 'confirm').click();
  assert.deepEqual([prepare.disabled, why.textContent], [true, W.over(2)]);
  assert.equal(ui.text('.rv-limit'), S.review.overLimit(3, 2));
  await prepare.click();
  await ui.screen.prepareBatch();
  assert.deepEqual(ui.server.posts(), [], 'a batch the server would refuse for its size is not sent');
  await ui.toggle('e_c3', 'confirm').click(); // taken back
  assert.deepEqual([prepare.disabled, why.textContent], [false, W.ready(2)]);

  // The model is read again and e_a1 has another revision: its decision is to be checked again first.
  world.queue[1] = { ...world.queue[1], revision: 2 };
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(ui.row('e_a1').querySelector('.rv-check').textContent, S.review.checkAgain);
  assert.deepEqual([prepare.disabled, why.textContent], [true, W.check(1)]);
  await prepare.click();
  await ui.screen.prepareBatch();
  assert.deepEqual(ui.server.posts(), []);
  await ui.toggle('e_a1', 'confirm').click(); // decided again, on the revision on screen
  assert.deepEqual([prepare.disabled, why.textContent], [false, W.ready(2)]);

  // A model on which no batch can be prepared keeps the button off, with the summary's reason above.
  world.summaryExtra = { canPrepare: false, prepareBlocked: { reason: 'invalid_model', errors: 2 }, validation: 'failed' };
  ui.screen.show(true);
  await ui.server.flush();
  assert.deepEqual([prepare.disabled, why.textContent], [true, W.blocked]);
  assert.match(ui.text('.rv-blocked'), new RegExp(escaped(S.review.blocked.invalid_model(2))));
  await prepare.click();
  await ui.screen.prepareBatch();
  assert.deepEqual(ui.server.posts(), []);
});

// A queue whose six rows stand in one list, and a batch that holds a seventh Edge.
function sixRows() {
  const world = model();
  world.lanes = [lane('L2', 'L1', 'depends_on', 6)];
  world.queue = [edgeRow('e_1x', REQ_A, HUB1), edgeRow('e_2x', REQ_B, HUB1), edgeRow('e_3x', REQ_C, HUB1), edgeRow('e_4x', REQ_A, HUB2), edgeRow('e_5x', REQ_B, HUB2), edgeRow('e_6x', REQ_C, HUB2)];
  const held = prepareIn(world, { decisions: [{ edgeId: 'e_r1', decision: 'reopen', revision: 1 }] });
  return { world, held };
}

test('a blocked batch removes nothing: every blocked decision says why on its row and in the tray, in words', async (t) => {
  const { world, held } = sixRows();
  // (The first decision was stored with the names of its row; the others by an earlier page, without.)
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_1x', 'confirm', 1, '', namesOf(world.queue[0])],
    ...['e_2x', 'e_3x', 'e_4x', 'e_5x', 'e_6x'].map((id) => [id, 'confirm']))) });
  const { prepare, why, refused } = trayOf(ui);
  const F = S.review.refused;
  assert.equal(refused.hidden, true);
  prepare.focus();
  const pressed = press(ui, prepare);
  await settled();
  const said = like(errorSample('decisions that cannot be prepared').body.error, { blocked: [
    { edgeId: 'e_1x', reason: 'missing' }, { edgeId: 'e_2x', reason: 'duplicate' }, { edgeId: 'e_3x', reason: 'revision', revision: 1, currentRevision: 2 },
    { edgeId: 'e_4x', reason: 'status', decision: 'confirm', currentStatus: 'confirmed' }, { edgeId: 'e_5x', reason: 'overlap', sessionId: held.id, sessionState: 'open' },
    { edgeId: 'e_6x', reason: 'cycle', cycle: { nodeIds: ['n_reqc', 'n_hub2', 'n_reqc'], nodeKeys: ['PRD-003', 'BIZ-002', 'PRD-003'], edgeIds: ['e_6x', 'e_b1', 'e_b2'], waiting: [] } }] });
  await ui.server.refuse(ui.server.posts()[0], said);
  await pressed;
  await ui.server.flush();
  assert.equal(ui.server.posts().length, 1, 'a refused request is not sent again by itself');
  assert.equal(stored(ui.storage).length, 6, 'nothing left the draft');
  assert.equal(ui.nav.hash, '#review', 'and the viewer is where the decisions are');

  // On each row, where the decision is made.
  const line = (id) => ui.row(id).querySelector('.rv-rowblocked');
  const W = F.reason;
  assert.deepEqual(['e_1x', 'e_2x', 'e_3x', 'e_4x', 'e_5x', 'e_6x'].map((id) => [line(id).hidden, line(id).textContent]), [
    [false, `${F.row} ${W.missing}`], [false, `${F.row} ${W.duplicate}`], [false, `${F.row} ${W.revision(1, 2)}`], [false, `${F.row} ${W.status(S.review.decision.confirm, 'confirmed')}`],
    [false, `${F.row} ${W.overlap(S.review.batch.states.open)} ${held.id}`], [false, `${F.row} ${W.cycle} PRD-003 → BIZ-002 → PRD-003 · ${F.cycleEdges} e_b1 e_b2`]]);
  // In the tray: what was refused, every Edge with its reason, and the server's own sentence.
  assert.equal(refused.hidden, false);
  assert.equal(refused.getAttribute('role'), 'alert');
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.prepare);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.prepare(6));
  const lines = () => refused.querySelectorAll('.rv-refusedlist li');
  assert.deepEqual(lines().map((item) => item.dataset.edge), ['e_1x', 'e_2x', 'e_3x', 'e_4x', 'e_5x'], 'the first five lines');
  const all = refused.querySelector('button.rv-showall');
  assert.deepEqual([all.textContent, all.getAttribute('aria-expanded')], [S.review.showAll(6), 'false'], 'and one button for the rest');
  await all.click();
  assert.deepEqual(lines().map((item) => item.dataset.edge), ['e_1x', 'e_2x', 'e_3x', 'e_4x', 'e_5x', 'e_6x']);
  assert.ok(lines()[2].textContent.includes(W.revision(1, 2)));
  assert.ok(lines()[0].textContent.startsWith('PRD-001 → BIZ-001: '), 'the Edge by the keys of its two Nodes');
  assert.ok(lines()[1].textContent.startsWith('e_2x: '), 'a decision stored without them: by the id of its Edge');
  assert.equal(refused.querySelector('.rv-said').textContent, `${F.said} REVIEW_BLOCKED ${said.message}`);
  assert.ok(focusOn(refused), 'the keyboard is on what the press led to');
  assert.deepEqual(failedPanes(ui.root, null), [], 'no pane failed to load: the page\'s recovery has nothing to read again');
  // What the server said of an Edge is what the page knows of it now: gone from the queue, or to be checked again.
  assert.equal(ui.row('e_3x').querySelector('.rv-check').textContent, S.review.checkAgain);
  assert.deepEqual(linesOf(trayOf(ui).gone).map((item) => item.dataset.edge), ['e_1x', 'e_4x'], 'missing, and confirmed elsewhere');
  assert.equal(prepare.getAttribute('aria-disabled'), null);
  assert.deepEqual([prepare.disabled, why.textContent], [true, S.review.prepareWhy.check(1)]);

  // A blocked decision that is taken out of the draft, or changed, is not said to be blocked any more.
  await lines()[1].querySelector('button.rv-unblock').click();
  assert.deepEqual(kinds(ui.storage).map(([id]) => id), ['e_1x', 'e_3x', 'e_4x', 'e_5x', 'e_6x']);
  assert.equal(line('e_2x').hidden, true);
  assert.deepEqual(lines().map((item) => item.dataset.edge), ['e_1x', 'e_3x', 'e_4x', 'e_5x', 'e_6x']);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.prepare(5));
  assert.ok(focusOn(refused), 'the [Remove] that was pressed is gone: the keyboard stays with the refusal');
  await ui.toggle('e_6x', 'reject').click();
  assert.equal(line('e_6x').hidden, true);
  assert.deepEqual(lines().map((item) => item.dataset.edge), ['e_1x', 'e_3x', 'e_4x', 'e_5x']);
  // The batch that holds an Edge opens from the reason.
  await line('e_5x').querySelector('button.rv-batchlink').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, `#review/batch/${held.id}`);
  assert.equal(cardOn(ui).dataset.session, held.id);
  // A new reading of the model judges every decision anew: what was refused on the reading before is not carried along.
  ui.screen.openRoute([]);
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(refused.hidden, true);
  assert.equal(line('e_5x').hidden, true);
});

test('a model whose confirmed Edges hold a cycle blocks the whole batch: the tray says so with the cycle, and no row is marked', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'], ['e_c3', 'reject'])) });
  const { prepare, refused } = trayOf(ui);
  const pressed = press(ui, prepare);
  await settled();
  await ui.server.refuse(ui.server.posts()[0], 'confirmed Edges of the model hold a cycle');
  await pressed;
  const F = S.review.refused;
  assert.equal(refused.hidden, false);
  assert.ok(refused.querySelector('.rv-wholecycle').textContent.startsWith(F.wholeCycle));
  assert.deepEqual(refused.querySelectorAll('.rv-cycleids .key').map((key) => key.textContent), ['BIZ-001', 'PRD-003', 'BIZ-001'], 'the Nodes of the cycle by their keys, in the order of the way');
  assert.deepEqual(refused.querySelectorAll('.rv-cycleids code').map((code) => code.textContent), ['e_outbound_intake', 'e_intake_outbound']);
  assert.equal(refused.querySelector('.rv-refusedlist'), null, 'no Edge of the batch is the reason');
  assert.deepEqual(ui.root.querySelectorAll('.rv-rowblocked').map((line) => line.hidden), [true, true, true]);
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm'], ['e_c3', 'reject']]);
  assert.equal(ui.server.posts().length, 1);
  await ui.toggle('e_a1', 'confirm').click(); // one decision taken back: the model still holds its cycle
  assert.equal(refused.hidden, false);
});

// --- every other refusal ------------------------------------------------------------------------------------
const C = S.review.refused.code;
const REFUSALS = [
  ['423 GUI_BUSY', (server, call) => server.refuse(call, { code: 'GUI_BUSY', message: 'the GUI is preparing another change', action: 'inspect', retryable: false }, 423), C.GUI_BUSY, 'the GUI is preparing another change'],
  ['423 STORE_BUSY', (server, call) => server.refuse(call, { code: 'STORE_BUSY', message: 'store is locked by pid 4242', action: 'retry', retryable: true }, 423), C.STORE_BUSY, 'store is locked by pid 4242'],
  ['400 COMPILE_ERROR', (server, call) => server.refuse(call, { code: 'COMPILE_ERROR', message: 'op_r001: edge e_a1 is not suggested', action: 'fix_input', retryable: false }, 400), C.COMPILE_ERROR, 'op_r001: edge e_a1 is not suggested'],
  ['400 INVALID_INPUT', (server, call) => server.refuse(call, { code: 'INVALID_INPUT', message: 'decisions[0].note has a control character', action: 'fix_input', retryable: false }, 400), C.INVALID_INPUT, 'decisions[0].note has a control character'],
  ['409 RECOVERY_REQUIRED', (server, call) => server.refuse(call, { code: 'RECOVERY_REQUIRED', message: 'transaction tx_0007 was interrupted', action: 'recover', retryable: false }), C.RECOVERY_REQUIRED, 'transaction tx_0007 was interrupted'],
  ['405 METHOD_NOT_ALLOWED', (server, call) => server.refuse(call, { code: 'METHOD_NOT_ALLOWED', message: 'POST is not allowed here', action: 'inspect', retryable: false }, 405), C.METHOD_NOT_ALLOWED, 'POST is not allowed here'],
  ['500 INTERNAL_ERROR', (server, call) => server.refuse(call, { code: 'INTERNAL_ERROR', message: 'HTTP 500', action: 'inspect', retryable: false }, 500), null, 'HTTP 500'],
  ['500 WORK_WRITE_FAILED', (server, call) => server.refuse(call, 'a write that failed half way'), C.WORK_WRITE_FAILED(2), 'No space left on device'],
  ['500 WORK_WRITE_FAILED before anything was written', (server, call) => server.refuse(call, 'a work folder that cannot be written'), C.WORK_WRITE_FAILED(0), 'nothing was written'],
];
// (A request that gets no answer at all is not a refusal: the page reads the work folder again. Its tests are further down.)
for (const [name, answer, words, message] of REFUSALS) {
  test(`a batch refused with ${name}: the tray says it in words with the server's message, the draft stays, and nothing is sent again by itself`, async (t) => {
    const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm', 1, 'a note'], ['e_c3', 'reject'], ['e_b2', 'defer'])) });
    const { prepare, why, refused } = trayOf(ui);
    prepare.focus();
    const pressed = press(ui, prepare);
    await settled();
    await answer(ui.server, ui.server.posts()[0]);
    await pressed;
    ui.timers.run();
    await ui.server.flush();
    assert.equal(ui.server.posts().length, 1, 'a request that writes is never retried by the page');
    assert.equal(refused.hidden, false);
    assert.equal(refused.querySelector('.rv-refusedtitle').textContent, S.review.refused.title.prepare);
    if (words) assert.ok(refused.querySelector('.rv-refusedwhy').textContent.includes(words), refused.textContent);
    else assert.ok(refused.querySelector('.rv-refusedwhy').textContent.length > 4);
    assert.ok(refused.querySelector('.rv-said').textContent.includes(message), 'the server\'s own message stands under the words');
    assert.equal(refused.querySelector('.rv-refusedlist'), null);
    if (name === '500 WORK_WRITE_FAILED') {
      assert.equal(refused.querySelector('.rv-written code.path').textContent, '/work/app/design/gui/20261110T013000Z-1a2b3c4d');
      assert.ok(refused.querySelector('.rv-written').textContent.endsWith(`${S.review.refused.written(2)} draft.json proposal.json`));
      assert.doesNotMatch(refused.querySelector('.rv-refusedwhy').textContent, /compile/i, 'the write can fail before compile ran: the words do not say that it succeeded');
    } else if (name.includes('WORK_WRITE_FAILED')) { // nothing is on disk: the folder is named, and no file
      assert.equal(refused.querySelector('.rv-written').textContent, '/work/app/design/gui/defers');
      assert.notEqual(C.WORK_WRITE_FAILED(0), C.WORK_WRITE_FAILED(2));
    }
    assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: 'a note' }, { edgeId: 'e_c3', decision: 'reject', revision: 1, note: '' },
      { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }], 'the draft is as it was');
    assert.equal(ui.nav.hash, '#review');
    assert.deepEqual(ui.root.querySelectorAll('.rv-rowblocked').map((line) => line.hidden), [true, true, true], 'no Edge was named');
    assert.deepEqual(failedPanes(ui.root, null), []);
    assert.ok(focusOn(refused));
    // The button is on again: pressing it is the viewer's own retry, and a batch that is prepared takes the refusal away.
    assert.deepEqual([prepare.disabled, prepare.getAttribute('aria-disabled'), prepare.textContent, why.textContent], [false, null, S.review.prepare, S.review.prepareWhy.ready(2)]);
    const again = press(ui, prepare);
    await ui.server.flush();
    await again;
    assert.equal(ui.server.posts().length, 2);
    assert.deepEqual(ui.server.posts()[1].body, ui.server.posts()[0].body);
    assert.equal(refused.hidden, true);
    assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']]);
  });
}

test('a batch refused because the model changed under it (STALE_REVISION): the tray names what changed, and the page judges those decisions anew', async (t) => {
  const world = model();
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_c3', 'confirm'], ['e_a1', 'confirm'], ['e_b2', 'reject'])) });
  const { prepare, why, refused } = trayOf(ui);
  const pressed = press(ui, prepare);
  await settled();
  // The model moved between the server's checks and its compile: e_c3 and e_a1 have a new revision, e_b2 changed in a way it does not tell.
  world.queue[0] = { ...world.queue[0], revision: 2 };
  world.queue[1] = { ...world.queue[1], revision: 3 };
  world.queue[2] = { ...world.queue[2], revision: 4 };
  const edges = gets(ui, '/api/review/edges/').length;
  const said = errorSample('a target changed between the checks and the compile').body.error;
  said.staleRevisions = [{ ...said.staleRevisions[0], targetId: 'e_c3' }, { ...said.staleRevisions[1], targetId: 'e_a1' }, { ...said.staleRevisions[2], targetId: 'e_b2' }];
  await ui.server.refuse(ui.server.posts()[0], said);
  await pressed;
  await ui.server.flush();
  const F = S.review.refused;
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.code.STALE_REVISION);
  assert.deepEqual(refused.querySelectorAll('.rv-stale li').map((item) => item.textContent),
    [`e_c3 ${F.stale(2)} · ${F.staleBy} chg_0003`, `e_a1 ${F.stale(3)}`, `e_b2 ${F.stale(0)}`], 'each target with its revision now, and the ChangeSet that changed it when the server knows');
  assert.ok(refused.querySelector('.rv-said').textContent.includes(said.message));
  assert.equal(stored(ui.storage).length, 3);
  assert.deepEqual(gets(ui, '/api/review/edges/').slice(edges).map((call) => call.path), ['/api/review/edges/e_b2'], 'the Edge the server could not tell about is read again');
  assert.deepEqual(['e_c3', 'e_a1', 'e_b2'].map((id) => Boolean(ui.row(id).querySelector('.rv-check'))), [true, true, true], 'all three are to be checked again');
  assert.deepEqual([prepare.disabled, why.textContent], [true, S.review.prepareWhy.check(3)], 'and are not sent as they are');
  assert.equal(ui.server.posts().length, 1);
});

// --- the batches and their states -------------------------------------------------------------------------
// A batch leaves the two states that hold Edges: its Edges are free again (abandoned, replaced) or
// decided (applied: another status and another revision).
function close(world, batch, state) {
  const after = { confirm: 'confirmed', reject: 'rejected', reopen: 'suggested' };
  const rows = world.batched.filter((row) => row.session.id === batch.id);
  world.batched = world.batched.filter((row) => row.session.id !== batch.id);
  for (const { session, ...row } of rows) {
    if (state === 'applied') (world.others = world.others || []).push({ ...row, status: after[session.decision], revision: row.revision + 1 });
    else (row.status === 'rejected' ? world.rejected : world.queue).push(row);
  }
  Object.assign(batch, { state, canPrepareAgain: false, canAbandon: false, notes: [], abandonedAt: state === 'abandoned' ? '2026-11-10T02:00:00Z' : null });
}

// Five batches, one of every state; `cards` in the order they were prepared (the last is the newest).
function fiveStates() {
  const world = model();
  const cards = ['e_c3', 'e_a1', 'e_b2', 'e_d4', 'e_f6'].map((edgeId) => prepareIn(world, { decisions: [{ edgeId, decision: 'confirm', revision: 1 }] }));
  close(world, cards[0], 'superseded');
  cards[0].supersededBy = cards[1].id;
  close(world, cards[1], 'abandoned');
  close(world, cards[2], 'applied');
  Object.assign(cards[3], { state: 'needs_re_prepare', notes: [] });
  world.batched = world.batched.map((row) => (row.session.id === cards[3].id ? { ...row, session: { ...row.session, state: 'needs_re_prepare' } } : row));
  return { world, cards };
}

async function at(t, parts, options) {
  const ui = mount(t, { project: EDIT, ...options });
  ui.nav.hash = parts.length ? `#review/${parts.join('/')}` : '#review';
  ui.screen.openRoute(parts);
  await ui.server.flush();
  return ui;
}

test('the batches stand above the Edges they hold, the ones that hold Edges first and the newest first; each opens its card, and "model changed" reads their states again', async (t) => {
  const { world, cards } = fiveStates();
  const ui = await at(t, ['view', 'batched'], { world });
  const B = S.review.batch;
  const box = ui.root.querySelector('.rv-sessions');
  assert.equal(box.hidden, false);
  assert.deepEqual(gets(ui, '/api/review/sessions').map((call) => [call.path, call.params]), [['/api/review/sessions', { limit: SESSION_PAGE, offset: 0 }]]);
  const lines = () => box.querySelectorAll('button.rv-session');
  assert.deepEqual(lines().map((line) => [line.dataset.session, seen(line.querySelector('.rv-state'))]), [
    [cards[4].id, B.states.open], [cards[3].id, B.states.needs_re_prepare], [cards[2].id, B.states.applied], [cards[1].id, B.states.abandoned], [cards[0].id, B.states.superseded]],
  'in the server\'s order: nothing is sorted here');
  assert.equal(box.querySelector('.rv-sesshead h4').textContent, `${B.list} 5`);
  assert.equal(box.querySelector('.rv-sessstates').textContent, CONTRACT.values.sessionStates.map((state) => `${B.states[state]} 1`).join(' · '));
  assert.equal(box.querySelector('.rv-sesspager'), null, 'one page');
  assert.equal(entriesOf(ui).batched.getAttribute('aria-current'), 'true');
  assert.equal(countOf(ui, 'batched'), '2');
  // Under them, the Edges the batches hold: each names its batch and what it decided, and has no toggle.
  assert.deepEqual(ui.ids(), ['e_d4', 'e_f6']);
  assert.equal(seen(ui.row('e_d4').querySelector('.rv-held')), `${B.states.needs_re_prepare} ${S.review.inBatch(S.review.decision.confirm)} ${cards[3].id}`);
  assert.equal(seen(ui.row('e_f6').querySelector('.rv-held')), `${B.states.open} ${S.review.inBatch(S.review.decision.confirm)} ${cards[4].id}`);
  assert.deepEqual(ui.root.querySelectorAll('.rv-list .rv-decide button'), [], 'its batch decided it');
  for (const key of ['c', 'r', 'd']) await ui.root.querySelector('.rv-list').fire('keydown', { key, target: ui.row('e_d4').querySelector('button.rv-open') });
  assert.deepEqual(stored(ui.storage), [], 'and no key decides it');
  // One stop for Tab; the arrow keys walk the batches.
  const stops = () => lines().filter((line) => line.getAttribute('tabindex') === '0');
  assert.deepEqual(stops(), [lines()[0]]);
  lines()[0].focus();
  let event = await box.fire('keydown', { key: 'ArrowDown', target: lines()[0] });
  assert.equal(event.defaultPrevented, true);
  assert.ok(focusOn(lines()[1]));
  assert.deepEqual(stops(), [lines()[1]]);
  await box.fire('keydown', { key: 'End', target: lines()[1] });
  assert.ok(focusOn(lines()[4]));
  await box.fire('keydown', { key: 'ArrowDown', target: lines()[4] });
  assert.ok(focusOn(lines()[4]));
  await box.fire('keydown', { key: 'Home', target: lines()[4] });
  assert.ok(focusOn(lines()[0]));
  event = await box.fire('keydown', { key: 'ArrowDown', target: lines()[0], metaKey: true });
  assert.equal(event.defaultPrevented, false);
  // The batch link of a row opens the card too, and is a stop only on the selected row.
  assert.equal(ui.row('e_d4').querySelector('button.rv-batchlink').getAttribute('tabindex'), '0');
  assert.equal(ui.row('e_f6').querySelector('button.rv-batchlink').getAttribute('tabindex'), '-1');

  // Each line opens the card of its batch, at the batch's address.
  lines()[2].focus();
  await lines()[2].click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, `#review/batch/${cards[2].id}`);
  assert.deepEqual(gets(ui, '/api/review/sessions/').map((call) => call.path), [`/api/review/sessions/${cards[2].id}`]);
  assert.equal(cardOn(ui).dataset.state, 'applied');
  assert.equal(box.hidden, true);
  assert.equal(ui.root.querySelector('.rv-list').hidden, true);
  assert.equal(ui.root.querySelector('.rv-listhead').hidden, true);
  assert.equal(ui.root.querySelector('.rv-pager').hidden, true);
  assert.ok(focusOn(ui.root.querySelector('.rv-card')), 'the line that was pressed is not on screen any more: the card has the keyboard');
  assert.equal(entriesOf(ui).batched.getAttribute('aria-current'), 'true', 'a card belongs to the batches');
  await cardOn(ui).querySelector('button.rv-cardback').click();
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.equal(box.hidden, false);
  assert.equal(ui.root.classList.contains('rv-wide'), false);
  assert.equal(gets(ui, '/api/review/sessions').filter((call) => call.path === '/api/review/sessions').length, 2, 'the viewer came back to the list: the batches are read again, as the numbers are');

  // The newest batch is applied in a terminal; "model changed" reads the states again.
  close(world, cards[4], 'applied');
  ui.screen.show(true);
  await ui.server.flush();
  assert.equal(gets(ui, '/api/review/sessions').filter((call) => call.path === '/api/review/sessions').length, 3);
  assert.deepEqual(lines().map((line) => [line.dataset.session, seen(line.querySelector('.rv-state'))]), [
    [cards[3].id, B.states.needs_re_prepare], [cards[4].id, B.states.applied], [cards[2].id, B.states.applied], [cards[1].id, B.states.abandoned], [cards[0].id, B.states.superseded]]);
  assert.deepEqual(ui.ids(), ['e_d4']);
  assert.equal(countOf(ui, 'batched'), '1');
});

test('the list of batches: none yet says where they will be kept; more than a page has a pager; entries that cannot be read are counted', async (t) => {
  const world = model();
  const ui = await at(t, ['view', 'batched'], { world });
  const B = S.review.batch;
  const box = ui.root.querySelector('.rv-sessions');
  assert.equal(box.querySelector('.rv-sessnone').textContent, `${B.none} ${B.kept('/work/app/design/gui')}`);
  assert.equal(ui.text('.rv-list'), S.review.empty.batched);
  assert.equal(box.querySelector('.rv-ignored'), null);

  for (let n = 0; n < 55; n += 1) world.sessions.push(like(cardOf(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] }), { state: 'applied', canPrepareAgain: false, canAbandon: false, notes: [] }));
  world.ignored = 2;
  ui.screen.show(true);
  await ui.server.flush();
  const lines = () => box.querySelectorAll('button.rv-session');
  assert.equal(lines().length, 50);
  assert.equal(box.querySelector('.rv-sesshead h4').textContent, `${B.list} 55`);
  const [newer, older] = box.querySelectorAll('.rv-sesspager button');
  assert.deepEqual([newer.textContent, newer.disabled, older.textContent, older.disabled], [B.newer, true, B.older, false]);
  assert.equal(box.querySelector('.rv-sesspager .sub').textContent, B.range(1, 50, 55));
  assert.equal(box.querySelector('.rv-ignored').textContent, B.ignored(2));
  older.focus();
  await older.click();
  await ui.server.flush();
  assert.deepEqual(gets(ui, '/api/review/sessions').at(-1).params, { limit: 50, offset: 50 });
  assert.equal(lines().length, 5);
  assert.equal(box.querySelector('.rv-sesspager .sub').textContent, B.range(51, 55, 55));
  assert.deepEqual(box.querySelectorAll('.rv-sesspager button').map((button) => button.disabled), [false, true]);
  assert.notEqual(focused(), globalThis.document.body, 'the keyboard is not lost with the page that was turned');
  assert.ok(box.contains(focused()));

  // A list of batches that fails says so in its own box, with [Try again]; the Edges under it are their own request.
  ui.screen.show(true);
  await settled();
  const [call] = ui.server.waiting('/api/review/sessions');
  await ui.server.fail(call, 'STORE_BUSY');
  await ui.server.flush();
  assert.deepEqual(failedPanes(ui.root, null), [{ code: 'STORE_BUSY', inDetail: false }], 'a read that failed: the page\'s recovery asks again');
  assert.deepEqual(ui.page.failures, ['STORE_BUSY']);
  const retry = box.querySelector('button.rv-retry');
  retry.focus();
  await retry.click();
  await ui.server.flush();
  assert.equal(lines().length, 5, 'the page that was on screen');
  assert.ok(box.contains(focused()));
});

test('a batch has its own address: it opens there, Back and Forward move between the card and the lists, and a batch the work folder does not have gives way to the batches', async (t) => {
  const { world, cards } = fiveStates();
  const open = cards[4];
  const ui = await at(t, ['batch', open.id], { world });
  assert.equal(cardOn(ui).dataset.session, open.id);
  assert.equal(cardOn(ui).dataset.state, 'open');
  assert.deepEqual(ui.server.calls.map((call) => call.path).sort(), ['/api/review/summary', `/api/review/sessions/${open.id}`].sort(), 'the card and the tab\'s number: no list is asked for');
  assert.deepEqual([ui.nav.pushed, ui.nav.replaced], [[], []], 'the address is the one that was opened');
  assert.equal(ui.screen.address, `#review/batch/${open.id}`);
  assert.equal(ui.root.querySelectorAll('button.rv-lane').filter((button) => button.getAttribute('aria-current') === 'true').length, 0);
  assert.equal(ui.root.querySelector('.rv-sessions').hidden, true);

  // Back to the queue, forward to the card: what the browser's buttons do is to open the address.
  ui.nav.hash = '#review';
  ui.screen.openRoute([]);
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-card').hidden, true);
  assert.equal(ui.root.querySelector('.rv-list').hidden, false);
  assert.deepEqual(ui.ids(), ['e_c3', 'e_a1'], 'the Edges of the batches that let go of them');
  assert.equal(ui.root.classList.contains('rv-wide'), false);
  ui.nav.hash = `#review/batch/${open.id}`;
  ui.screen.openRoute(['batch', open.id]);
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-card').hidden, false);
  assert.equal(cardOn(ui).dataset.session, open.id);
  assert.equal(gets(ui, `/api/review/sessions/${open.id}`).length, 1, 'the same reading of the model: the card is the one that was read');
  ui.nav.hash = '#review/view/batched';
  ui.screen.openRoute(['view', 'batched']);
  await ui.server.flush();
  assert.equal(ui.root.querySelector('.rv-sessions').hidden, false);
  assert.equal(ui.root.querySelector('.rv-card').hidden, true);
  // Another batch: its card replaces the one before, which is not shown while the new one is read.
  ui.nav.hash = `#review/batch/${cards[2].id}`;
  ui.screen.openRoute(['batch', cards[2].id]);
  await settled();
  assert.equal(cardOn(ui), null, 'nothing of the other batch can be acted on meanwhile');
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, cards[2].id);
  assert.deepEqual([ui.nav.pushed, ui.nav.replaced], [[], []]);

  // A batch that is not in the work folder (a link of yesterday): the batches, and a word about it.
  ui.nav.hash = '#review/batch/20251231T000000Z-ffffffff';
  ui.screen.openRoute(['batch', '20251231T000000Z-ffffffff']);
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.deepEqual(ui.nav.replaced, ['#review/view/batched'], 'the address is corrected in place: Back does not return to the address that could not be shown');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.routeMiss.batch, 'info']);
  assert.equal(ui.root.querySelector('.rv-sessions').hidden, false);
  assert.deepEqual(ui.page.failures, [], 'a batch that is not there is no failure of the page');
  // An address that names no batch at all is not asked for.
  const asked = ui.server.calls.length;
  ui.nav.hash = '#review/batch/..';
  ui.screen.openRoute(['batch', '..']);
  await ui.server.flush();
  assert.equal(ui.nav.hash, '#review/view/batched');
  assert.equal(ui.server.calls.length, asked);

  // "model changed" while a card is shown reads the card again: its state is the server's, computed anew.
  ui.screen.openRoute(['batch', open.id]);
  await ui.server.flush();
  close(world, open, 'applied');
  const before = gets(ui, `/api/review/sessions/${open.id}`).length;
  ui.screen.show(true);
  await settled();
  assert.equal(cardOn(ui).dataset.state, 'open', 'the card stays while it is read again');
  await ui.server.flush();
  assert.equal(gets(ui, `/api/review/sessions/${open.id}`).length, before + 1);
  assert.equal(cardOn(ui).dataset.state, 'applied');
  assert.equal(cardOn(ui).querySelector('.rv-next').textContent, S.review.batch.next.applied);
  assert.deepEqual(cardOn(ui).querySelectorAll('.rv-cardactions button'), []);

  // A card that cannot be read says so with [Try again], as every pane of the tab does.
  ui.screen.show(true);
  await settled();
  await ui.server.fail(ui.server.waiting(`/api/review/sessions/${open.id}`)[0], 'GUI_BUSY');
  await ui.server.flush();
  assert.deepEqual(failedPanes(ui.root, null), [{ code: 'GUI_BUSY', inDetail: false }]);
  const retry = ui.root.querySelector('.rv-card button.rv-retry');
  retry.focus();
  await retry.click();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.state, 'applied');
  assert.ok(focusOn(ui.root.querySelector('.rv-card')));
});

test('in a narrow window a card takes the place of the list, and the evidence has no pane of its own beside it', async (t) => {
  const { world, cards } = fiveStates();
  const ui = await at(t, [], { world });
  ui.page.narrow = true;
  ui.screen.setPane('evidence');
  ui.nav.hash = `#review/batch/${cards[4].id}`;
  ui.screen.openRoute(['batch', cards[4].id]);
  await ui.server.flush();
  assert.equal(ui.root.dataset.pane, 'list', 'the card is in the centre: the pane that would show nothing is left');
  assert.equal(ui.root.classList.contains('rv-wide'), true);
});

// --- the copy buttons -------------------------------------------------------------------------------------
test('under 1024 px a card has the one column every pane has there, whatever the wide layout gives it', () => {
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  const wide = css.indexOf('.review.rv-wide .rv-body { grid-template-columns: clamp(');
  const narrow = css.indexOf('@media (max-width: 1023px) {', wide);
  assert.ok(wide > 0 && narrow > wide, 'the card takes the evidence column in a wide window, and the narrow rules come after it');
  const block = css.slice(narrow, css.indexOf('\n}\n', narrow));
  // The wide rule names the card's layout with a class more than the narrow one-column rule: that one has to name it too.
  assert.match(block, /\.rv-body, \.review\.rv-wide \.rv-body \{ grid-template-columns: minmax\(0, 1fr\); \}/);
  // The table of decisions is wider than a narrow window and scrolls in its own box, with the words only a screen reader reads.
  assert.match(css, /\n\.rv-tablewrap \{ position: relative; /);
  assert.match(css, /\n\.rv-table \{ width: 100%; min-width: \d+px; /);
  assert.match(css, /\n\.sr-only \{ position: absolute; /);
});

test('a press on [Copy] copies the line and says so; without a clipboard the line is selected and the card says which key copies it', async (t) => {
  const { world, cards } = fiveStates();
  const clipboard = { ok: true, written: [], selected: [], selectable: true };
  const copier = { write: async (text) => { clipboard.written.push(text); return clipboard.ok; }, select: (el) => { clipboard.selected.push(el); return clipboard.selectable; } };
  const ui = await at(t, ['batch', cards[4].id], { world, copier });
  const B = S.review.batch;
  const [, approve, apply] = cardOn(ui).querySelectorAll('button.rv-copy');  // the one line, then the two steps
  const said = () => cardOn(ui).querySelectorAll('.rv-cmdsaid').map((el) => el.textContent);
  approve.focus();
  await approve.click();
  assert.deepEqual(clipboard.written, [cards[4].commands.approve], 'the line as the server gave it');
  assert.deepEqual(said(), ['', S.copied, '']);
  assert.deepEqual(ui.page.toasts.at(-1), [S.copied, undefined]);
  assert.ok(focusOn(approve), 'the card is not drawn anew: the keyboard stays on the button');
  await apply.click();
  assert.deepEqual(clipboard.written, [cards[4].commands.approve, cards[4].commands.apply]);
  assert.deepEqual(said(), ['', S.copied, S.copied]);
  assert.deepEqual(clipboard.selected, []);
  // The browser refuses the clipboard (no permission, an address that is not a secure context).
  clipboard.ok = false;
  await approve.click();
  assert.equal(clipboard.selected.length, 1);
  assert.equal(clipboard.selected[0].textContent, cards[4].commands.approve, 'the whole line is selected');
  assert.deepEqual(said(), ['', B.selected, S.copied]);
  clipboard.selectable = false;
  await apply.click();
  assert.deepEqual(said(), ['', B.selected, B.copyFailed]);
  assert.deepEqual(ui.server.posts(), [], 'copying sends nothing');
});

// --- [Prepare again] ----------------------------------------------------------------------------------------
// A batch of three decisions of which one Edge changed and one vanished since.
// What [Prepare again] leaves out of the tray for the batch of movedBatch(), as it is stored with the draft.
const LEFT_OUT = [
  { edgeId: 'e_a1', decision: 'reject', revision: 1, currentRevision: 2, why: 'changed', from: 'PRD-002', to: 'BIZ-001', lane: 'L2-L1-depends_on' },
  { edgeId: 'e_b2', decision: 'confirm', revision: 1, currentRevision: null, why: 'gone', from: 'PRD-003', to: 'BIZ-002', lane: 'L2-L1-depends_on' }];

// What [Prepare again] stores of that batch with the draft: which batch the next one replaces, the decisions
// it left out, and what the batch holds of the Edge it put back (the page tells by it what was changed here).
const replacesOf = (batch) => ({ id: batch.id, edgeIds: ['e_c3'], leftOut: LEFT_OUT, hash8: batch.hash8, holds: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }] });
function movedBatch() {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }, { edgeId: 'e_a1', decision: 'reject', revision: 1 },
    { edgeId: 'e_b2', decision: 'confirm', revision: 1 }] });
  world.batched = world.batched.map((row) => (row.id === 'e_a1' ? { ...row, revision: 2 } : row)).map((row) => ({ ...row, session: { ...row.session, state: 'needs_re_prepare' } }));
  world.missing.add('e_b2');
  Object.assign(batch, { state: 'needs_re_prepare', notes: [] });
  return { world, batch };
}

test('[Prepare again] puts the decisions whose Edge is unchanged back into the tray, lists the others as "decide again", and the next batch replaces the old one', async (t) => {
  const { world, batch } = movedBatch();
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_d4', 'reject'])) });
  const { prepare, why, replace } = trayOf(ui);
  const B = S.review.batch;
  assert.deepEqual(cardOn(ui).querySelectorAll('.rv-table tbody tr').map((row) => row.querySelectorAll('td')[6].textContent), [B.table.same, B.table.changed(1, 2), B.table.gone]);
  assert.equal(replace.hidden, true);
  const again = cardOn(ui).querySelector('button.rv-again');
  again.focus();
  await again.click();
  await ui.server.flush();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: '' }, { edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }],
    'the decision that still stands, with its note and the revision the batch saw; what the draft held stays');
  assert.deepEqual(draftReplaces(ui.storage, KEY), replacesOf(batch),
    'kept with the draft: a page load does not forget which batch is replaced, nor which of its decisions were left out, nor what the batch holds of the one put back');
  assert.deepEqual(ui.server.posts(), [], 'nothing is sent by [Prepare again] itself');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.restored(1, 2), 'info']);
  assert.ok(focusOn(cardOn(ui).querySelector('button.rv-again')), 'the card was drawn anew under the keyboard');
  // The tray says which batch the next one replaces, and which decisions were left out and why.
  assert.equal(replace.hidden, false);
  assert.ok(replace.textContent.startsWith(`${S.review.replaceNote} ${batch.id}`));
  assert.equal(replace.querySelector('.rv-againbox strong').textContent, S.review.again(2));
  assert.deepEqual(replace.querySelectorAll('.rv-againlist li').map((item) => [item.dataset.edge, item.textContent]), [
    ['e_a1', `PRD-002 → BIZ-001 · ${S.review.decision.reject} · ${S.review.againWhy.changed(1, 2)}`],
    ['e_b2', `PRD-003 → BIZ-002 · ${S.review.decision.confirm} · ${S.review.againWhy.gone}`]], 'each by the keys of its two Nodes');
  assert.deepEqual([prepare.disabled, why.textContent], [false, S.review.prepareWhy.ready(2)]);

  // The next [Prepare batch] names the old batch, once.
  const pressed = press(ui, prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: null }, { edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }],
    supersedes: batch.id });
  await ui.server.flush();
  await pressed;
  const fresh = world.sessions[0];
  assert.equal(cardOn(ui).dataset.session, fresh.id);
  assert.equal(cardOn(ui).querySelector('.rv-replaces').textContent, `${B.supersedes} ${batch.id}`);
  assert.equal(batch.state, 'superseded');
  assert.equal(replace.hidden, true);
  assert.equal(draftReplaces(ui.storage, KEY), null);
  assert.equal(ui.storage.data.has(KEY), false, 'the draft is empty');
  // A batch prepared after that replaces none.
  await entriesOf(ui).queue.click();
  await ui.server.flush();
  await ui.toggle('e_a1', 'confirm').click();
  const next = press(ui, prepare);
  await ui.server.flush();
  await next;
  assert.deepEqual(ui.server.posts()[1].body, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 2, note: null }] }, 'no "supersedes"');
});

test('[Prepare again] with nothing left to keep says so and puts nothing back; "Keep that batch" takes the decisions out again', async (t) => {
  const { world, batch } = movedBatch();
  world.batched = world.batched.map((row) => (row.id === 'e_c3' ? { ...row, revision: 5 } : row)); // the third Edge changed as well
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_d4', 'reject'])) });
  await cardOn(ui).querySelector('button.rv-again').click();
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.restoredNone, 'info']);
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject']]);
  assert.equal(draftReplaces(ui.storage, KEY), null);
  assert.equal(trayOf(ui).replace.hidden, true);

  world.batched = world.batched.map((row) => (row.id === 'e_c3' ? { ...row, revision: 1 } : row));
  ui.screen.show(true);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  await ui.server.flush();
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject'], ['e_c3', 'confirm']]);
  const keep = trayOf(ui).replace.querySelector('button.rv-keepbatch');
  keep.focus();
  await keep.click();
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject']], 'only what [Prepare again] put back is taken out');
  assert.equal(draftReplaces(ui.storage, KEY), null);
  assert.equal(trayOf(ui).replace.hidden, true);
  assert.notEqual(focused(), globalThis.document.body, 'the button that was pressed is gone: the keyboard is not');
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: null }] }, 'and the next batch replaces nothing');
  await ui.server.flush();
  await pressed;
  assert.equal(batch.state, 'needs_re_prepare', 'the old batch is as it was');

  // Taking the restored decision back by hand does the same: a batch is only replaced by decisions taken from it.
  await ui.server.flush();
  ui.screen.openRoute(['batch', batch.id]);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  assert.deepEqual(draftReplaces(ui.storage, KEY), replacesOf(batch));
  ui.screen.decide({ id: 'e_c3', status: 'suggested', revision: 1 }, 'confirm'); // the pressed toggle pressed again
  assert.equal(trayOf(ui).replace.hidden, true);
  assert.equal(draftReplaces(ui.storage, KEY), null);
});

test('a batch is replaced once, also when a decision [Prepare again] put back stays in the draft because its Edge left the model before the press', async (t) => {
  const { world, batch } = movedBatch();
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_d4', 'reject'])) });
  await cardOn(ui).querySelector('button.rv-again').click();
  await ui.server.flush();
  assert.deepEqual(draftReplaces(ui.storage, KEY), replacesOf(batch));
  world.missing.add('e_c3'); // decided and removed in a terminal meanwhile
  ui.screen.show(true); // "model changed"
  await ui.server.flush();
  assert.equal(trayOf(ui).why.textContent, S.review.prepareWhy.ready(1), 'the decision whose Edge is gone is not sent');
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: null }], supersedes: batch.id });
  await ui.server.flush();
  await pressed;
  assert.equal(batch.state, 'superseded');
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm']], 'the decision that was not sent stays, listed as no longer in the queue');
  assert.equal(draftReplaces(ui.storage, KEY), null, 'and no later batch names the batch that is replaced already');
  assert.equal(trayOf(ui).replace.hidden, true);
});

test('the batch to be replaced is closed or gone meanwhile: the request is refused in words, the decisions stay, and the next press prepares them as a batch of their own', async (t) => {
  for (const [how, words] of [['abandoned', S.review.refused.code.SESSION_CLOSED(S.review.batch.states.abandoned)], ['gone', S.review.refused.code.SESSION_GONE]]) {
    const { world, batch } = movedBatch();
    const ui = await at(t, ['batch', batch.id], { world });
    await cardOn(ui).querySelector('button.rv-again').click();
    await ui.server.flush();
    const { prepare, refused, replace } = trayOf(ui);
    if (how === 'abandoned') close(world, batch, 'abandoned'); // in another window
    else {
      close(world, batch, 'abandoned');
      world.sessions = [];
    }
    const summaries = gets(ui, '/api/review/summary').length;
    const pressed = press(ui, prepare);
    await ui.server.flush();
    await pressed;
    assert.equal(ui.server.posts()[0].body.supersedes, batch.id);
    assert.equal(refused.hidden, false, how);
    assert.equal(refused.querySelector('.rv-refusedwhy').textContent, words);
    assert.equal(replace.hidden, true, 'nothing is replaced any more');
    assert.equal(draftReplaces(ui.storage, KEY), null);
    assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm']], 'the decision stays');
    assert.equal(gets(ui, '/api/review/summary').length, summaries + 1, 'the work folder is not what the page last read');
    const again = press(ui, prepare);
    await ui.server.flush();
    await again;
    assert.deepEqual(ui.server.posts()[1].body, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: 'n1' }] });
    assert.equal(cardOn(ui).dataset.session, world.sessions[0].id);
    assert.equal(refused.hidden, true);
  }
});

// --- [Abandon] ------------------------------------------------------------------------------------------------
test('[Abandon] asks first; "Keep" sends nothing; a yes sends one request, and the batch then reads abandoned with its Edges back in the queue', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }, { edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world });
  const B = S.review.batch;
  const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
  assert.equal(countOf(ui, 'queue'), '4');
  button('abandon').focus();
  await button('abandon').click();
  assert.equal(cardOn(ui).querySelector('.rv-abandonask').textContent, B.abandonAsk(2));
  assert.ok(focusOn(button('abandonno')), 'the keyboard is on the answer that changes nothing');
  assert.deepEqual(ui.server.posts(), [], 'the question sends nothing');
  await button('abandonno').click();
  assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null);
  assert.ok(focusOn(button('abandon')));
  assert.deepEqual(ui.server.posts(), []);
  await ui.screen.abandonBatch();
  assert.deepEqual(ui.server.posts(), [], 'without the question answered with yes nothing is abandoned');

  await button('abandon').click();
  button('abandonyes').focus();
  const summaries = gets(ui, '/api/review/summary').length;
  const pressed = press(ui, button('abandonyes'));
  await settled();
  assert.deepEqual(ui.server.posts().map((call) => [call.method, call.path, call.body]), [['POST', `/api/review/sessions/${batch.id}/abandon`, {}]]);
  assert.equal(button('abandonyes').getAttribute('aria-busy'), 'true');
  assert.equal(button('abandonyes').textContent, B.abandoning);
  assert.ok(focusOn(button('abandonyes')), 'the button waits under the keyboard');
  assert.equal(trayOf(ui).prepare.getAttribute('aria-disabled'), null, 'the tray has nothing to send, so its button is off, not waiting');
  await button('abandonyes').click();
  await button('again').click();
  await ui.screen.abandonBatch();
  assert.equal(ui.server.posts().length, 1, 'one request');
  await ui.server.flush();
  await pressed;
  assert.equal(ui.server.posts().length, 1);
  assert.equal(cardOn(ui).dataset.state, 'abandoned');
  assert.equal(cardOn(ui).querySelector('.rv-next').textContent, B.next.abandoned(2, 0), 'both Edges were suggested: both are back in the queue');
  assert.deepEqual(cardOn(ui).querySelectorAll('.rv-cardactions button'), []);
  assert.equal(gets(ui, `/api/review/sessions/${batch.id}`).length, 1, 'the answer is the card: it is not read once more');
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1);
  assert.deepEqual([countOf(ui, 'queue'), countOf(ui, 'batched')], ['6', '0']);
  assert.ok(focusOn(ui.root.querySelector('.rv-card')), 'the buttons are gone: the card has the keyboard');
  assert.equal(ui.nav.hash, `#review/batch/${batch.id}`);
});

test('an abandon that is refused says so on the card, and a batch that turned out to be closed is read again', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_a1', 'reject'])) });
  const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
  await button('abandon').click();
  close(world, batch, 'applied'); // applied in a terminal since the card was read
  const pressed = press(ui, button('abandonyes'));
  await ui.server.flush();
  await pressed;
  const notice = cardOn(ui).querySelector('.rv-cardnotice');
  assert.equal(notice.querySelector('.rv-refusedtitle').textContent, S.review.refused.title.abandon);
  assert.equal(notice.querySelector('.rv-refusedwhy').textContent, S.review.refused.code.ABANDON_CLOSED(S.review.batch.states.applied));
  assert.ok(notice.querySelector('.rv-said').textContent.includes('SESSION_CLOSED'));
  assert.equal(cardOn(ui).dataset.state, 'applied', 'the card is the batch as it is now');
  assert.equal(gets(ui, `/api/review/sessions/${batch.id}`).length, 2);
  assert.equal(trayOf(ui).refused.hidden, true, 'the tray\'s own refusals are about the draft');
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'reject']], 'the draft has nothing to do with it');
  assert.deepEqual(failedPanes(ui.root, null), []);
  assert.equal(ui.server.posts().length, 1);

  // Busy: the question stays answered with nothing, and the viewer can press again.
  const other = prepareIn(world, { decisions: [{ edgeId: 'e_b2', decision: 'confirm', revision: 1 }] });
  ui.screen.openRoute(['batch', other.id]);
  await ui.server.flush();
  await button('abandon').click();
  const busy = press(ui, button('abandonyes'));
  await settled();
  await ui.server.refuse(ui.server.posts()[1], { code: 'GUI_BUSY', message: 'the GUI is preparing another change' }, 423);
  await busy;
  await ui.server.flush();
  assert.equal(cardOn(ui).querySelector('.rv-cardnotice .rv-refusedwhy').textContent, S.review.refused.code.GUI_BUSY);
  assert.equal(cardOn(ui).dataset.state, 'open');
  assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null, 'the question is asked anew for another try');
  assert.equal(ui.server.posts().length, 2, 'and is not sent again by itself');
});

// --- defers ---------------------------------------------------------------------------------------------------
test('defers stay in the draft until [Save defers] is pressed; the press records every defer and undefer at once, and they leave the draft', async (t) => {
  const world = model();
  world.deferred = [{ ...edgeRow('e_x9', FLOW_E, HUB2), defer: { note: 'old', recordedAt: '2026-11-09T08:00:00.000000Z' } }];
  const ui = await opened(t, { project: EDIT, world, storage: memory(draftOf(['e_c3', 'defer', 1, 'ask the UX team'], ['e_a1', 'confirm'], ['e_x9', 'undefer'])) });
  const { prepare, save, defersWhy } = trayOf(ui);
  assert.deepEqual([save.disabled, save.textContent, defersWhy.textContent], [false, S.review.saveDefers(2), S.review.defersWhy.ready(2)]);
  assert.deepEqual(ui.root.querySelectorAll('.rv-count').map((count) => count.textContent), ['Confirm 1', 'Reject 0', 'Defer 1', `${S.review.decision.undefer} 1`]);
  await ui.toggle('e_b2', 'defer').click();
  assert.equal(save.textContent, S.review.saveDefers(3), 'the count is shown before anything is saved');
  assert.deepEqual(ui.server.posts(), [], 'deciding sends nothing: a defer is in the browser until the press');
  assert.equal(countOf(ui, 'deferred'), '1');

  const summaries = gets(ui, '/api/review/summary').length;
  save.focus();
  const pressed = press(ui, save);
  await settled();
  assert.deepEqual(ui.server.posts().map((call) => [call.method, call.path]), [['POST', '/api/review/defers']]);
  assert.deepEqual(ui.server.posts()[0].body, { items: [{ edgeId: 'e_c3', revision: 1, action: 'defer', note: 'ask the UX team' }, { edgeId: 'e_x9', revision: 1, action: 'undefer', note: null },
    { edgeId: 'e_b2', revision: 1, action: 'defer', note: null }] }, 'all of them in one request; the confirm is not one of them');
  assert.deepEqual([save.disabled, save.getAttribute('aria-disabled'), save.getAttribute('aria-busy'), save.textContent], [false, 'true', 'true', S.review.savingDefers]);
  assert.equal(defersWhy.textContent, S.review.defersWhy.sending);
  assert.equal(prepare.getAttribute('aria-disabled'), 'true', '[Prepare batch] waits for it');
  assert.ok(focusOn(save));
  await save.click();
  await prepare.click();
  assert.equal(ui.server.posts().length, 1);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm']], 'what was recorded left the draft; the confirm stays');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.defersSaved(2, 1), 'info']);
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1);
  assert.deepEqual([countOf(ui, 'queue'), countOf(ui, 'deferred')], ['5', '2']);
  assert.deepEqual(ui.ids(), ['e_a1'], 'the list was read again: the deferred Edges are not in the queue');
  assert.deepEqual([save.disabled, save.getAttribute('aria-disabled'), save.textContent], [true, null, S.review.saveDefers(0)]);
  assert.notEqual(focused(), globalThis.document.body, 'the button that was pressed is off now: the keyboard is not lost');
  assert.equal(ui.nav.hash, '#review', 'the viewer stays where the defers were made');

  // The deferred list: when each defer was recorded and its note; the only toggle takes the Edge back.
  await entriesOf(ui).deferred.click();
  await ui.server.flush();
  assert.deepEqual(ui.ids(), ['e_c3', 'e_b2']);
  const recorded = localTime(sample('defers', 'the defers were saved').result.recordedAt);
  assert.equal(ui.row('e_c3').querySelector('.rv-deferred').textContent, `${S.review.deferredAt(recorded)} · ${S.review.deferredNoteOf('ask the UX team')}`);
  assert.equal(ui.row('e_b2').querySelector('.rv-deferred').textContent, S.review.deferredAt(recorded));
  assert.deepEqual(ui.row('e_c3').querySelectorAll('.rv-decide button').map((toggle) => toggle.textContent), [S.review.decision.undefer]);
  for (const key of ['c', 'r', 'd']) await ui.root.querySelector('.rv-list').fire('keydown', { key, target: ui.row('e_c3').querySelector('button.rv-open') });
  assert.deepEqual(kinds(ui.storage), [['e_a1', 'confirm']], 'no key decides what the row has no button for');
  await ui.toggle('e_c3', 'undefer').click();
  assert.equal(ui.row('e_c3').dataset.decision, 'undefer');
  assert.equal(save.textContent, S.review.saveDefers(1));
  assert.equal(ui.server.posts().length, 1, 'the undefer too waits for the press');
  const second = press(ui, save);
  await ui.server.flush();
  await second;
  assert.deepEqual(ui.server.posts()[1].body, { items: [{ edgeId: 'e_c3', revision: 1, action: 'undefer', note: null }] });
  assert.deepEqual(ui.ids(), ['e_b2'], 'the deferred list was read again');
  assert.deepEqual([countOf(ui, 'queue'), countOf(ui, 'deferred')], ['6', '1']);
});

test('defers that cannot be recorded leave the draft as it is and say why on the row and in the tray', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_c3', 'defer'], ['e_a1', 'defer'], ['e_b2', 'confirm'])) });
  const { save, refused } = trayOf(ui);
  const F = S.review.refused;
  save.focus();
  const pressed = press(ui, save);
  await settled();
  const said = like(errorSample('defers that cannot be saved').body.error, { blocked: [{ edgeId: 'e_c3', reason: 'status', action: 'defer', currentStatus: 'confirmed' }] });
  await ui.server.refuse(ui.server.posts()[0], said);
  await pressed;
  await ui.server.flush();
  assert.equal(stored(ui.storage).length, 3);
  assert.equal(refused.querySelector('.rv-refusedtitle').textContent, F.title.defers);
  assert.equal(refused.querySelector('.rv-refusedwhy').textContent, F.blocked.defers(1));
  assert.deepEqual(refused.querySelectorAll('.rv-refusedlist li').map((item) => item.dataset.edge), ['e_c3']);
  assert.equal(ui.row('e_c3').querySelector('.rv-rowblocked').textContent, `${F.row} ${F.reason.status(S.review.decision.defer, 'confirmed')}`);
  assert.equal(ui.row('e_a1').querySelector('.rv-rowblocked').hidden, true);
  assert.ok(focusOn(refused));
  assert.equal(ui.server.posts().length, 1);
  assert.deepEqual(ui.root.querySelectorAll('.rv-gone li code').map((code) => code.textContent), ['e_c3'], 'the Edge was confirmed elsewhere: its defer is listed apart');
  assert.equal(save.textContent, S.review.saveDefers(1), 'and is not sent again');
});

// --- a lane deferred as a whole ---------------------------------------------------------------------------------
function longLane(count) {
  const world = model();
  const rows = Array.from({ length: count }, (_, n) => edgeRow(`e_rel${String(n).padStart(3, '0')}`, n % 2 ? FLOW_D : FLOW_E, n % 3 ? REQ_A : REQ_B, { type: 'related_to' }));
  world.queue = [...world.queue.filter((row) => row.type !== 'related_to'), ...rows];
  world.lanes[3] = lane('L3', 'L2', 'related_to', count);
  return world;
}

test('a related_to lane can be deferred as a whole: one action puts a defer for every Edge of the lane into the draft, and nothing is recorded before [Save defers]', async (t) => {
  const world = longLane(120);
  const ui = await opened(t, { project: EDIT, world });
  assert.equal(ui.root.querySelector('button.rv-deferlane'), null, 'not on a lane whose Edges move impact');
  ui.screen.openRoute(['pair', 'L3-L2', 'related_to']);
  await ui.server.flush();
  const whole = () => ui.root.querySelector('.rv-listhead button.rv-deferlane');
  assert.equal(whole().textContent, S.review.deferLane(120), 'the count is said before anything is done');
  assert.equal(whole().getAttribute('title'), S.review.deferLaneTitle);
  await ui.toggle('e_rel001', 'confirm').click(); // one Edge of the lane is decided already
  const finds = gets(ui, '/api/find').length;
  const edges = gets(ui, '/api/review/edges/').length;
  whole().focus();
  const pressed = press(ui, whole());
  await settled();
  assert.equal(whole().getAttribute('aria-busy'), 'true');
  assert.equal(whole().textContent, S.review.deferringLane);
  assert.ok(focusOn(whole()), 'the head was drawn anew: the keyboard is on the button that took its place');
  await whole().click();
  await ui.server.flush();
  await pressed;
  assert.deepEqual(gets(ui, '/api/find').slice(finds).map((call) => call.params),
    [0, 50, 100].map((offset) => ({ kind: 'suggested_edges', view: 'queue', limit: PAGE, offset, pair: 'L3-L2', type: 'related_to' })), 'every page of the lane, once; a second press read nothing');
  const draft = stored(ui.storage);
  assert.equal(draft.length, 120);
  assert.deepEqual(draft.find((item) => item.edgeId === 'e_rel001'), { edgeId: 'e_rel001', decision: 'confirm', revision: 1, note: '' }, 'a decision that was made stays');
  assert.equal(draft.filter((item) => item.decision === 'defer').length, 119);
  assert.deepEqual(draft.find((item) => item.edgeId === 'e_rel119'), { edgeId: 'e_rel119', decision: 'defer', revision: 1, note: '' }, 'with the revision the server showed');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.laneDeferred(119, 1), 'info']);
  assert.deepEqual(ui.pressed('e_rel000'), ['defer']);
  assert.deepEqual(ui.pressed('e_rel001'), ['confirm']);
  assert.equal(ui.root.querySelector('.rv-count-defer').textContent, 'Defer 119');
  assert.equal(trayOf(ui).save.textContent, S.review.saveDefers(119), 'the count is shown before it is saved');
  assert.equal(whole().getAttribute('aria-busy'), null);
  assert.deepEqual(ui.server.posts(), [], 'nothing is recorded yet');
  await ui.server.flush();
  assert.equal(gets(ui, '/api/review/edges/').length, edges, 'each Edge was read with its page: none is read one by one');

  const saved = press(ui, trayOf(ui).save);
  await settled();
  assert.equal(ui.server.posts().length, 1);
  assert.equal(ui.server.posts()[0].body.items.length, 119);
  assert.ok(ui.server.posts()[0].body.items.every((item) => item.action === 'defer' && item.revision === 1));
  await ui.server.flush();
  await saved;
  assert.deepEqual(kinds(ui.storage), [['e_rel001', 'confirm']]);
  assert.deepEqual(ui.ids(), ['e_rel001'], 'the lane was read again');
});

test('a lane deferred as a whole gives nothing to a viewer who moved on, and a failed read adds nothing', async (t) => {
  const ui = await at(t, ['pair', 'L3-L2', 'related_to'], { world: longLane(120) });
  const whole = () => ui.root.querySelector('.rv-listhead button.rv-deferlane');
  const pressed = press(ui, whole());
  await settled();
  ui.nav.hash = '#review/view/rejected';
  ui.screen.openRoute(['view', 'rejected']);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(stored(ui.storage), [], 'the lane on screen is another: its Edges were not what was asked for');
  assert.equal(ui.page.toasts.length, 0);

  ui.screen.openRoute(['pair', 'L3-L2', 'related_to']);
  await ui.server.flush();
  const again = press(ui, whole());
  await settled();
  const [first] = ui.server.waiting('/api/find');
  await ui.server.answer(first);
  await ui.server.fail(ui.server.waiting('/api/find')[0], 'STORE_BUSY');
  await again;
  assert.deepEqual(stored(ui.storage), [], 'half a lane is not deferred');
  assert.equal(ui.page.toasts.at(-1)[1], 'error');
  assert.equal(whole().getAttribute('aria-busy'), null, 'the button is ready for another try');
  assert.deepEqual(ui.server.posts(), []);
});

// --- late answers --------------------------------------------------------------------------------------------
test('the answer of [Prepare batch] comes after the viewer left the tab: the draft loses that batch, and the tab\'s place and address are left alone', async (t) => {
  const ui = await opened(t, { project: EDIT, storage: memory(draftOf(['e_a1', 'confirm'], ['e_c3', 'reject'], ['e_b2', 'defer'])) });
  const summaries = gets(ui, '/api/review/summary').length;
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  ui.page.open = false; // the viewer went to another tab
  ui.nav.hash = '#flow';
  await ui.server.flush();
  await pressed;
  assert.deepEqual(kinds(ui.storage), [['e_b2', 'defer']], 'the batch was prepared: its decisions are not offered again');
  assert.equal(ui.nav.hash, '#flow', 'the address of the other tab is not written over');
  assert.deepEqual(ui.nav.pushed, []);
  assert.equal(cardOn(ui), null, 'nothing is drawn behind the other tab');
  assert.deepEqual(ui.page.toasts.at(-1), [S.review.prepared(ui.world.sessions[0].hash8), 'info'], 'the viewer is told');
  assert.equal(gets(ui, '/api/review/summary').length, summaries + 1, 'the number on the tab is read again');
  assert.equal(ui.tab.querySelector('.rv-badge').textContent, '4');
  // Back on the tab: the list is read again, without the Edges of the batch.
  const finds = gets(ui, '/api/find').length;
  ui.page.open = true;
  ui.nav.hash = '#review';
  ui.screen.show();
  await ui.server.flush();
  assert.deepEqual(gets(ui, '/api/find').slice(finds).map((call) => call.params.view), ['queue', 'batched'],
    'the list, and once which Edges the batches hold: a decision is still in the draft');
  assert.deepEqual(ui.ids(), ['e_b2']);
});

test('the answer of a request that writes comes after the page changed to another project: that project\'s draft is not touched, the draft that was sent is settled where it is stored', async (t) => {
  const other = `${DRAFT_KEY}:/work/other`;
  const storage = memory({ ...draftOf(['e_a1', 'confirm'], ['e_c3', 'reject'], ['e_b2', 'defer']),
    [other]: JSON.stringify({ version: 1, entries: [{ edgeId: 'e_a1', decision: 'reject', revision: 1, note: 'another project, the same id' }, { edgeId: 'e_b2', decision: 'defer', revision: 1, note: '' }] }) });
  const ui = await opened(t, { project: EDIT, storage });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  ui.page.project = { ...EDIT, projectRoot: '/work/other' }; // a GUI started later on the same address
  ui.screen.show(true);
  await ui.server.flush();
  await pressed;
  assert.deepEqual([...draftRead(storage, other).values()].map((item) => [item.edgeId, item.decision, item.note]), [['e_a1', 'reject', 'another project, the same id'], ['e_b2', 'defer', '']],
    'the other project\'s decisions on Edges of the same id stay');
  assert.deepEqual(kinds(storage), [['e_b2', 'defer']], 'the draft that was sent is without its batch');
  assert.deepEqual([...ui.screen.draft.values()].map((item) => [item.edgeId, item.decision]), [['e_a1', 'reject'], ['e_b2', 'defer']], 'and the page holds the draft of the project it shows');
  assert.equal(cardOn(ui), null, 'the card of the other project\'s batch is not opened');
  assert.deepEqual(ui.nav.pushed, []);

  // The same for defers.
  const saved = press(ui, trayOf(ui).save);
  await settled();
  ui.page.project = EDIT;
  ui.screen.show(true);
  await ui.server.flush();
  await saved;
  assert.deepEqual([...draftRead(storage, other).keys()], ['e_a1'], 'the defer that was recorded left the draft it came from');
  assert.deepEqual(kinds(storage), [['e_b2', 'defer']], 'and the draft of the project on screen keeps its own defer of the same Edge id');
  // A refusal that comes late is not shown on another project's draft.
  const refusedLate = press(ui, trayOf(ui).save);
  await settled();
  ui.page.project = { ...EDIT, projectRoot: '/work/other' };
  ui.screen.show(true);
  await ui.server.refuse(ui.server.posts().at(-1), 'defers that cannot be saved');
  await ui.server.flush();
  await refusedLate;
  assert.equal(trayOf(ui).refused.hidden, true);
  assert.deepEqual(kinds(storage), [['e_b2', 'defer']]);
});

test('the answer of [Abandon] comes after the page changed to another project: that project\'s draft and what it replaces are left alone', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const other = `${DRAFT_KEY}:/work/other`;
  // The other project (a copy of this one's folder, say) has a batch of the same id, which its draft is about to replace.
  const kept = { version: 1, entries: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }], replaces: { id: batch.id, edgeIds: ['e_a1'] } };
  const storage = memory({ [other]: JSON.stringify(kept) });
  const ui = await at(t, ['batch', batch.id], { world, storage });
  await cardOn(ui).querySelector('button.rv-abandon').click();
  const pressed = press(ui, cardOn(ui).querySelector('button.rv-abandonyes'));
  await settled();
  assert.equal(ui.server.posts().length, 1);
  ui.page.project = { ...EDIT, projectRoot: '/work/other' }; // a GUI started later on the same address
  ui.screen.show(true);
  await ui.server.flush();
  await pressed;
  assert.deepEqual(JSON.parse(storage.getItem(other)), kept, 'the abandon of one project\'s batch does not end what the other project\'s draft replaces');
  assert.deepEqual(draftReplaces(storage, other), { id: batch.id, edgeIds: ['e_a1'], leftOut: [] });
  assert.equal(trayOf(ui).replace.hidden, false);
  assert.equal(ui.server.posts().length, 1);
});

test('the stored draft of a project the page no longer shows is settled without the Edges a request took over', () => {
  const storage = memory();
  const draft = draftMap(entry('e_1', 'confirm'), entry('e_2', 'reject', 3, 'n'), entry('e_3', 'defer'));
  draftWrite(storage, KEY, draft, { id: OPEN.id, edgeIds: ['e_1'] });
  assert.equal(draftSettle(storage, KEY, ['e_1', 'e_9']), 1, 'one decision was taken');
  assert.deepEqual([...draftRead(storage, KEY).values()], [entry('e_2', 'reject', 3, 'n'), entry('e_3', 'defer')]);
  assert.deepEqual(draftReplaces(storage, KEY), { id: OPEN.id, edgeIds: ['e_1'], leftOut: [] }, 'defers replace no batch');
  assert.equal(draftSettle(storage, KEY, ['e_2'], { replaced: true }), 1);
  assert.equal(draftReplaces(storage, KEY), null, 'the batch that was replaced is replaced');
  assert.equal(draftSettle(storage, KEY, ['e_zz']), 0);
  assert.equal(draftSettle(storage, KEY, ['e_3']), 1);
  assert.equal(storage.data.has(KEY), false, 'an empty draft leaves nothing behind');
  assert.equal(draftSettle(storage, KEY, ['e_3']), 0, 'nothing stored: nothing to settle');
});

// --- two windows ---------------------------------------------------------------------------------------------
test('two windows: after a batch is prepared in one the other does not offer those decisions again, and sees the batch when it next reads', async (t) => {
  const browser = browserData(draftOf(['e_a1', 'confirm'], ['e_c3', 'reject'], ['e_b2', 'defer']));
  const world = model();
  const a = await opened(t, { project: EDIT, world, storage: browser.open() });
  const b = await opened(t, { project: EDIT, world, storage: browser.open() });
  assert.deepEqual([b.pressed('e_a1'), b.pressed('e_c3'), b.pressed('e_b2')], [['confirm'], ['reject'], ['defer']]);
  assert.equal(trayOf(b).prepare.disabled, false);
  const pressed = press(a, trayOf(a).prepare);
  await a.server.flush();
  await pressed;
  assert.deepEqual(kinds(a.storage), [['e_b2', 'defer']]);
  // The other window took the draft as it is stored now.
  assert.deepEqual([b.pressed('e_a1'), b.pressed('e_c3'), b.pressed('e_b2')], [[], [], ['defer']], 'the decisions of the batch are not in its draft any more');
  assert.deepEqual([trayOf(b).prepare.disabled, trayOf(b).why.textContent], [true, S.review.prepareWhy.defersOnly]);
  await trayOf(b).prepare.click();
  await b.screen.prepareBatch();
  assert.deepEqual(b.server.posts(), [], 'so it cannot send them a second time');
  // When it next reads, the batch is there and its Edges are out of the queue.
  b.screen.show(true);
  await b.server.flush();
  assert.equal(countOf(b, 'batched'), '2');
  assert.deepEqual(b.ids(), ['e_b2']);
  await entriesOf(b).batched.click();
  await b.server.flush();
  assert.deepEqual(b.root.querySelectorAll('button.rv-session').map((line) => line.dataset.session), [world.sessions[0].id]);

  // [Prepare again] in one window: the other knows which batch the next one replaces, and sends it so.
  a.screen.openRoute(['batch', world.sessions[0].id]);
  await a.server.flush();
  await cardOn(a).querySelector('button.rv-again').click();
  await a.server.flush();
  assert.equal(trayOf(b).replace.hidden, false);
  assert.ok(trayOf(b).replace.textContent.includes(world.sessions[0].id));
  const old = world.sessions[0].id;
  const second = press(b, trayOf(b).prepare);
  await settled();
  assert.equal(b.server.posts()[0].body.supersedes, old);
  await b.server.flush();
  await second;
  assert.equal(trayOf(a).replace.hidden, true, 'and the first window is told that it is done');
  assert.deepEqual(kinds(a.storage), [['e_b2', 'defer']]);

  // Defers recorded in one window leave the draft of both.
  const saved = press(a, trayOf(a).save);
  await a.server.flush();
  await saved;
  assert.deepEqual(stored(b.storage), []);
  assert.equal(trayOf(b).save.disabled, true);
});

// --- rules of the write side, each held by a test of its own ------------------------------------------------
test('the [Abandon] question is asked of one card: another card and "model changed" close it, and a press that follows abandons nothing', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['batch', first.id], { world });
  const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
  await button('abandon').click();
  assert.notEqual(cardOn(ui).querySelector('.rv-abandonask'), null);
  ui.screen.openRoute(['batch', second.id]); // another card (a link, Back, Forward)
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, second.id);
  assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null, 'the question asked on the first card does not stand open on the second');
  assert.equal(button('abandonyes'), null);
  await ui.screen.abandonBatch();
  assert.deepEqual(ui.server.posts(), [], 'and nothing is abandoned without a question of its own');

  await button('abandon').click();
  assert.notEqual(cardOn(ui).querySelector('.rv-abandonask'), null);
  ui.screen.show(true); // "model changed": the card is read again and may say something else
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, second.id);
  assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null, 'the question was asked of the card as it was read before');
  await ui.screen.abandonBatch();
  assert.deepEqual(ui.server.posts(), []);
  assert.deepEqual([first.state, second.state], ['open', 'open']);
});

test('a batch that was abandoned is no longer the one the tray replaces: its decisions stay, and the next batch names none', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }, { edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world });
  const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
  await button('again').click();
  assert.deepEqual(draftReplaces(ui.storage, KEY), { id: batch.id, edgeIds: ['e_c3', 'e_a1'], leftOut: [], hash8: batch.hash8,
    holds: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: '' }, { edgeId: 'e_a1', decision: 'reject', revision: 1, note: '' }] });
  assert.equal(trayOf(ui).replace.hidden, false);
  await button('abandon').click();
  const pressed = press(ui, button('abandonyes'));
  await ui.server.flush();
  await pressed;
  assert.equal(batch.state, 'abandoned');
  assert.equal(draftReplaces(ui.storage, KEY), null, 'nothing is left to replace');
  assert.equal(trayOf(ui).replace.hidden, true);
  assert.deepEqual(kinds(ui.storage), [['e_c3', 'confirm'], ['e_a1', 'reject']], 'the decisions stay: their Edges are free again');
  const next = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts().at(-1).body, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1, note: null }, { edgeId: 'e_a1', decision: 'reject', revision: 1, note: null }] },
    'no "supersedes" for a batch that is abandoned: the server would refuse the request');
  await ui.server.flush();
  await next;
  assert.equal(cardOn(ui).dataset.session, world.sessions[0].id);
  assert.equal(world.sessions[0].supersedes, null);
});

test('a stored "replaces" whose id is not a session id is not taken: no text of the storage reaches the request or the tray as a batch', async (t) => {
  const entries = [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }];
  const storedAs = (replaces) => memory({ [KEY]: JSON.stringify({ version: 1, entries, replaces }) });
  for (const id of ['../../etc', '<b>20261110T013001Z-00000001</b>', '20261110T013001Z-00000001/abandon', '', 7, null]) {
    assert.equal(draftReplaces(storedAs({ id, edgeIds: ['e_a1'] }), KEY), null, String(id));
  }
  assert.deepEqual(draftReplaces(storedAs({ id: '20261110T013001Z-00000001', edgeIds: ['e_a1'] }), KEY), { id: '20261110T013001Z-00000001', edgeIds: ['e_a1'], leftOut: [] }, 'an id of the shape the server makes is');
  const ui = await at(t, [], { storage: storedAs({ id: '../../etc', edgeIds: ['e_a1'] }) });
  assert.equal(trayOf(ui).replace.hidden, true);
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: null }] });
  await ui.server.flush();
  await pressed;
});

test('the answer of a card that is not the one wanted any more is dropped: another batch was opened meanwhile, or the viewer left the tab', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['view', 'batched'], { world });
  const cardReads = (id) => ui.server.waiting(`/api/review/sessions/${id}`);
  ui.screen.openRoute(['batch', first.id]);
  await settled();
  const [late] = cardReads(first.id);
  ui.screen.openRoute(['batch', second.id]); // before the first card is here
  await ui.server.flush(late);
  assert.equal(cardOn(ui).dataset.session, second.id);
  await ui.server.answer(late);
  assert.equal(cardOn(ui).dataset.session, second.id, 'the late answer of the first card does not take the place of the second');
  assert.equal(ui.nav.hash, '#review/view/batched', 'openRoute follows the address, it does not write it');

  ui.screen.openRoute(['batch', first.id]);
  await settled();
  const [away] = cardReads(first.id);
  ui.page.open = false; // another tab of the page
  await ui.server.answer(away);
  assert.equal(cardOn(ui), null, 'an answer that comes while the tab is away draws nothing');
  ui.page.open = true;
  ui.screen.show();
  await ui.server.flush();
  assert.equal(cardOn(ui).dataset.session, first.id, 'the card is read when the tab is shown again');
});

test('the answer of a list of batches that is not the reading on screen any more is dropped', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['view', 'batched'], { world });
  const lines = () => ui.root.querySelectorAll('button.rv-session').map((button) => button.dataset.session);
  const listReads = () => ui.server.waiting('/api/review/sessions').filter((call) => call.path === '/api/review/sessions');
  assert.deepEqual(lines(), [first.id]);
  ui.screen.show(true); // "model changed": everything is read again
  for (let round = 0; round < 10 && !listReads().length; round += 1) {
    await settled();
    for (const call of ui.server.waiting()) if (!listReads().includes(call)) await ui.server.answer(call);
  }
  const [late] = listReads();
  assert.ok(late, 'the list of batches of that reading is on its way');
  ui.screen.show(true); // and once more before it is here
  await ui.server.flush(late);
  assert.deepEqual(lines(), [first.id]);
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] }); // what a later answer of the old reading would show
  await ui.server.answer(late);
  assert.deepEqual(lines(), [first.id], 'the answer of the reading before is not drawn over the list of this one');
  ui.screen.show(true);
  await ui.server.flush();
  assert.deepEqual(lines(), [second.id, first.id], 'the next reading shows the new batch');
});

test('a refusal of [Abandon] that comes after the viewer moved on is said in a toast, not on the card that is on screen then', async (t) => {
  const F = S.review.refused;
  const busy = { code: 'GUI_BUSY', message: 'the GUI is preparing another change' };
  for (const moved of ['another card', 'another tab']) {
    const world = model();
    const first = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
    const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
    const ui = await at(t, ['batch', first.id], { world });
    const button = (name) => cardOn(ui).querySelector(`button.rv-${name}`);
    await button('abandon').click();
    const pressed = press(ui, button('abandonyes'));
    await settled();
    const [post] = ui.server.posts();
    if (moved === 'another card') {
      ui.screen.pick({ kind: 'batch', id: second.id });
      await ui.server.flush(post);
      assert.equal(cardOn(ui).dataset.session, second.id);
    } else ui.page.open = false;
    await ui.server.refuse(post, busy, 423);
    await pressed;
    await ui.server.flush();
    assert.deepEqual(ui.page.toasts.at(-1), [`${F.title.abandon} ${F.code.GUI_BUSY}`, 'error'], `${moved}: the viewer is told where they are`);
    if (moved === 'another tab') {
      ui.page.open = true;
      ui.screen.show();
      await ui.server.flush();
      assert.equal(cardOn(ui).dataset.session, first.id);
    }
    assert.equal(cardOn(ui).querySelector('.rv-cardnotice'), null, `${moved}: the card on screen says nothing of a request that was not made on it now`);
    assert.equal(cardOn(ui).querySelector('.rv-abandonask'), null);
    assert.deepEqual([first.state, second.state], ['open', 'open']);
    assert.equal(ui.server.posts().length, 1);
  }
});

test('[Prepare again] leaves a decision the tray already holds for an Edge as it is, with its note', async (t) => {
  const { world, batch } = movedBatch(); // its decision on e_c3 is "confirm" with the note "n1"
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_c3', 'reject', 1, 'decided otherwise since'])) });
  await cardOn(ui).querySelector('button.rv-again').click();
  await ui.server.flush();
  assert.deepEqual(stored(ui.storage), [{ edgeId: 'e_c3', decision: 'reject', revision: 1, note: 'decided otherwise since' }], 'the decision of the draft is not overwritten by the batch\'s');
  assert.deepEqual(draftReplaces(ui.storage, KEY), replacesOf(batch));
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_c3', decision: 'reject', revision: 1, note: 'decided otherwise since' }], supersedes: batch.id });
  await ui.server.flush();
  await pressed;
});

test('[Prepare again] on a second batch lets go of the first: one batch is replaced at a time, and the first keeps its decisions', async (t) => {
  const world = model();
  const first = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const second = prepareIn(world, { decisions: [{ edgeId: 'e_a1', decision: 'reject', revision: 1 }] });
  const ui = await at(t, ['batch', first.id], { world, storage: memory(draftOf(['e_d4', 'reject'])) });
  await cardOn(ui).querySelector('button.rv-again').click();
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject'], ['e_c3', 'confirm']]);
  ui.screen.openRoute(['batch', second.id]);
  await ui.server.flush();
  await cardOn(ui).querySelector('button.rv-again').click();
  await ui.server.flush();
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject'], ['e_a1', 'reject']], 'the decisions taken from the first batch left the tray; the viewer\'s own stays');
  assert.deepEqual(draftReplaces(ui.storage, KEY), { id: second.id, edgeIds: ['e_a1'], leftOut: [], hash8: second.hash8, holds: [{ edgeId: 'e_a1', decision: 'reject', revision: 1, note: '' }] });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.deepEqual(ui.server.posts()[0].body, { decisions: [{ edgeId: 'e_d4', decision: 'reject', revision: 1, note: null }, { edgeId: 'e_a1', decision: 'reject', revision: 1, note: null }], supersedes: second.id });
  await ui.server.flush();
  await pressed;
  assert.deepEqual([first.state, second.state], ['open', 'superseded'], 'the first batch is as it was');
});

test('the pager of the batches turns one page at a time: a second press before the page is here asks for nothing', async (t) => {
  const world = model();
  for (let n = 0; n < 120; n += 1) world.sessions.push(like(cardOf(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] }), { state: 'applied', canPrepareAgain: false, canAbandon: false, notes: [] }));
  const ui = await at(t, ['view', 'batched'], { world });
  const box = ui.root.querySelector('.rv-sessions');
  const listReads = () => gets(ui, '/api/review/sessions').filter((call) => call.path === '/api/review/sessions');
  const older = () => box.querySelectorAll('.rv-sesspager button')[1];
  const before = listReads().length;
  await older().click();
  await older().click(); // pressed again while the second page is on its way
  ui.screen.turnSessions(1);
  await settled();
  assert.equal(listReads().length, before + 1, 'one request');
  await ui.server.flush();
  assert.deepEqual(listReads().at(-1).params, { limit: 50, offset: 50 });
  assert.equal(box.querySelector('.rv-sesspager .sub').textContent, S.review.batch.range(51, 100, 120), 'the page after the one that was on screen, not the one after that');
  await older().click();
  await ui.server.flush();
  assert.equal(box.querySelector('.rv-sesspager .sub').textContent, S.review.batch.range(101, 120, 120), 'a press after the page is here turns again');
});

test('the reason a decision was refused with stands on its row only while that decision is in the draft', async (t) => {
  const storage = browserData(draftOf(['e_a1', 'confirm'], ['e_b2', 'confirm'])).open();
  const ui = await at(t, [], { storage });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  await ui.server.refuse(ui.server.posts()[0], like(errorSample('decisions that cannot be prepared').body.error, { blocked: [
    { edgeId: 'e_a1', reason: 'duplicate' }, { edgeId: 'e_b2', reason: 'duplicate' }] }));
  await pressed;
  await ui.server.flush();
  const line = (id) => ui.row(id).querySelector('.rv-rowblocked');
  assert.deepEqual([line('e_a1').hidden, line('e_b2').hidden], [false, false]);
  // Another window takes the decision on e_b2 back: this window takes the stored draft.
  storage.data.set(KEY, JSON.stringify({ version: 1, entries: [{ edgeId: 'e_a1', decision: 'confirm', revision: 1, note: '' }] }));
  for (const heard of storage.listeners) heard({ key: KEY, newValue: storage.data.get(KEY), storageArea: storage });
  await ui.server.flush();
  assert.deepEqual(ui.pressed('e_b2'), []);
  assert.deepEqual([line('e_a1').hidden, line('e_b2').hidden, line('e_b2').textContent], [false, true, ''], 'a row without a decision says nothing of a refused one');
  assert.equal(trayOf(ui).refused.hidden, false, 'the refusal stands for the decision that is left');
});

test('[Prepare again] does nothing while a request that writes is on its way', async (t) => {
  const world = model();
  const batch = prepareIn(world, { decisions: [{ edgeId: 'e_c3', decision: 'confirm', revision: 1 }] });
  const ui = await at(t, ['batch', batch.id], { world, storage: memory(draftOf(['e_d4', 'reject'])) });
  const pressed = press(ui, trayOf(ui).prepare);
  await settled();
  assert.equal(ui.server.posts().length, 1);
  ui.screen.prepareAgain(); // however it is reached while the card's button waits
  assert.deepEqual(kinds(ui.storage), [['e_d4', 'reject']], 'nothing is put into a draft whose decisions are being sent');
  assert.equal(draftReplaces(ui.storage, KEY), null);
  assert.equal(trayOf(ui).replace.hidden, true);
  await ui.server.flush();
  await pressed;
  assert.equal(ui.storage.data.has(KEY), false);
  assert.equal(batch.state, 'open');
});
