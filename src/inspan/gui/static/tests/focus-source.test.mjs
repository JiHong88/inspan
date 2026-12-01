// Where a Node came from and what wrote it (stage P4) on the Connections screen (focus.mjs): the card's
// source line and last-ChangeSet line with the number of the Node's history, the Source lens, their
// addresses, and the entries of wiring.mjs defaultLens that stage adds. The server is the stand-in of
// source-contract.json (source-standin.mjs), which faults any request, argument or field that file does
// not name; the Node routes are the stand-in of focus-contract.json and the reach that of lens-contract.json.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';

import { DOC_ID, LENSES, PAGE, ROWS, SCREEN_ROWS, SECTION_MARK, SECTION_STATES, SOURCE_CAPS, SOURCE_PARTS, approvalWords, fitRows, focusAddress, historyQuery, ledgerCutWords,
  lensParts, newSource, operationTarget, otherAddress, parseFocusRoute } from '../focus.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { LENS_ENTRIES, defaultLens } from '../wiring.mjs';
import { settled } from './fake-dom.mjs';
import { WHOLE, mount, partsOf } from './focus-standin.mjs';
import * as home from './home-standin.mjs';
import { CONTRACT, sample } from './source-contract.mjs';
import { sourceOf } from './source-standin.mjs';

const { values } = CONTRACT;
const C = S.focus.source;
const LAST = S.focus.last;
const L = S.focus.srcLens;
const O = S.focus.other;
const G = S.focus.group;
const UX = WHOLE.result.target.id; // UX-011 of the stand-in's model
const API = 'n_api_order'; // API-001, the first row of UX-011's group L4 (down)
const TARGET = (({ id, key, title, layer, type, lifecycle }) => ({ id, key, title, layer, type, lifecycle }))(WHOLE.result.target);
const TWO = sample('source', 'a Node of two batches').result; // what the stand-in answers for a Node of its model
const HISTORY = (id) => `/api/find?kind=changes&node=${id}&limit=1`;
const texts = (els) => els.map((el) => el.textContent);
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
const tabs = (root) => [...root.querySelectorAll('.fx-lenses [role=tab]')];
const onTab = (root) => tabs(root).find((tab) => tab.getAttribute('aria-selected') === 'true');
const line = (page) => page.root.querySelector('.fx-card .fx-src');
const srcLine = (page) => page.root.querySelector('.fx-srcline');
const lastLine = (page) => page.root.querySelector('.fx-lastline');
const hist = (page) => page.root.querySelector('.fx-hist');
const lens = (page) => page.root.querySelector('.fx-srclens');
const at = (page, act, where) => page.act(act).find((el) => el.dataset.at === where);
// The stand-in answers UX-011 as the sample `name` does, changed by `change`, of the snapshot of the model.
function answerAs(page, name, change = () => {}) {
  const answer = sourceOf(TARGET, name);
  answer.gui.snapshotHash = WHOLE.gui.snapshotHash;
  change(answer.result);
  page.srv.source.answers.set(`source/${UX}`, answer);
  return answer.result;
}
// The stand-in says an answer is over a cap of the contract; the page read no field the answer lacks and no listener threw.
const overCap = (page) => {
  assert.ok(page.srv.faults.length > 0, 'the answer is over a cap of the contract');
  assert.deepEqual(page.srv.faults.filter((fault) => /^(the page read|a listener threw)/.test(fault)), []);
};

// --- the rules, with their collaborators passed in ----------------------------------------------------------

test('the addresses of the Source lens and of the three new screens are the contract\'s, written and read back; an id is held to the server\'s pattern of its route', () => {
  const { addresses, patterns } = values;
  const ids = { doc: 'f_bd24ac903e4ba5be.2', batch: 'b_one', change: 'chg_0767e45035a157b38e224d58e590706d' };
  assert.equal(focusAddress(UX, 'source'), addresses.source.replace('{id}', UX));
  assert.deepEqual(parseFocusRoute(partsOf(focusAddress(UX, 'source'))), { kind: 'node', id: UX, lens: 'source' });
  for (const [kind, id] of Object.entries(ids)) {
    assert.equal(otherAddress(kind, id), addresses[kind].replace('{id}', id), kind);
    assert.deepEqual(parseFocusRoute(partsOf(otherAddress(kind, id))), { kind, id }, kind);
  }
  assert.equal(DOC_ID.source, `^${patterns.document}$`, 'a document id is the index\'s file id (gui_find.FILE_ID): it may end in .N');
  // Every other way of writing them names nothing the screen shows: an id of another pattern, a part too many or too few.
  for (const parts of [['batch', 'b_one.2'], ['change', 'chg_a.b'], ['node', ids.doc], ['node', ids.doc, 'source'], ['doc', 'f_'], ['doc', `f_${'0'.repeat(79)}`], ['doc', 'a%20b'],
    ['batch'], ['change', ids.change, 'more'], ['node', UX, 'sources'], ['doc', ids.doc, 'source'], ['rule', UX, 'source']]) {
    assert.deepEqual(parseFocusRoute(parts), { kind: 'unshowable' }, parts.join('/'));
  }
  assert.deepEqual(parseFocusRoute(['doc', 'f_0123456789abcdef', '']), { kind: 'doc', id: 'f_0123456789abcdef' }, 'a slash at the end changes nothing');
});

test('defaultLens gives each entry of stage P4 the lens source-contract.json names; kind and layer change nothing', () => {
  assert.deepEqual(Object.keys(values.lensEntries).sort(), ['batch', 'change', 'changes', 'doc', 'search', 'source']);
  for (const [entry, wanted] of Object.entries(values.lensEntries)) {
    assert.equal(LENS_ENTRIES[entry], wanted, entry);
    for (const kind of ['node', 'rule', 'file', null, undefined]) {
      for (const layer of [...values.layers, null, undefined]) assert.equal(defaultLens({ kind, layer, entry }), wanted, `${entry} ${kind} ${layer}`);
    }
  }
  assert.equal(LENSES.at(-1), 'source', 'the Source lens comes last in the bar');
});

test('the words of an approval, of a cut answer and the way an operation\'s target leads', () => {
  const at = (when) => `@${when}`;
  const approved = { status: 'approved', approvedBy: 'reviewer', approvedAt: '2026-11-01T09:59:00Z', approvedVia: 'interactive_tty' };
  assert.equal(approvalWords(approved, EN, at), `approved by reviewer (${EN.focus.approval.via.interactive_tty}, @2026-11-01T09:59:00Z)`);
  assert.equal(approvalWords(approved, KO, at), `승인: reviewer, ${KO.focus.approval.via.interactive_tty}, @2026-11-01T09:59:00Z`, 'the contract\'s words: 승인: {approvedBy}, {approvedVia}, {approvedAt}');
  assert.equal(approvalWords({ ...approved, approvedVia: null }, EN, at), 'approved by reviewer (@2026-11-01T09:59:00Z)', 'a field that is absent is left out');
  assert.equal(approvalWords({ ...approved, approvedBy: null, approvedVia: null, approvedAt: null }, KO, at), '승인');
  // Under ChangeSet Focus's own label "승인" the words do not say it again.
  assert.equal(approvalWords(approved, KO, at, KO.focus.approval.approvedFact), `reviewer, ${KO.focus.approval.via.interactive_tty}, @2026-11-01T09:59:00Z`);
  assert.equal(approvalWords({ ...approved, approvedBy: null, approvedVia: null, approvedAt: null }, KO, at, KO.focus.approval.approvedFact), '승인됨');
  assert.equal(approvalWords(approved, EN, at, EN.focus.approval.approvedFact), `by reviewer (${EN.focus.approval.via.interactive_tty}, @2026-11-01T09:59:00Z)`);
  assert.equal(approvalWords({ ...approved, approvedVia: 'by_hand' }, EN, at), 'approved by reviewer (by_hand, @2026-11-01T09:59:00Z)', 'a value with no word is shown as it is');
  const none = { status: 'not_required', approvedBy: null, approvedAt: null, approvedVia: null };
  assert.equal(approvalWords(none, EN, at), 'approval not required');
  assert.equal(approvalWords(none, KO, at), '승인 필요 없음');
  assert.equal(approvalWords({ ...none, status: 'pending' }, EN, at), EN.focus.approval.status.pending);
  assert.equal(approvalWords(null, EN, at), EN.focus.approval.none);
  assert.deepEqual(ledgerCutWords(null), []);
  assert.deepEqual(ledgerCutWords({ rows: ROWS, chars: 24 }), [S.focus.cutChars(24), S.focus.cutCounts], '6 rows a group is no cut of the lists');
  assert.deepEqual(ledgerCutWords({ rows: 3, chars: 16 }), [S.focus.cutChars(16), S.focus.cutLists(3), S.focus.cutCounts]);
  // A Node opens itself, an Edge its `from` Node, a file its screen; a target the model does not have now leads nowhere.
  const [node] = sample('change', 'a ChangeSet of a batch').result.operations.groups.find((group) => group.entity === 'node').rows;
  assert.deepEqual(operationTarget(node), { kind: 'node', node: { id: node.id, key: node.node.key, title: node.node.title, layer: node.node.layer } });
  const [edge] = sample('change', 'a review ChangeSet').result.operations.groups[0].rows;
  assert.deepEqual(operationTarget(edge), { kind: 'node', node: { id: edge.edge.from.id, key: edge.edge.from.key, title: null, layer: edge.edge.from.layer } });
  const [file] = sample('change', 'a ChangeSet of a batch').result.operations.groups.find((group) => group.entity === 'artifact').rows;
  assert.deepEqual(operationTarget(file), { kind: 'file', id: file.id });
  assert.equal(operationTarget(sample('change', 'a revert').result.operations.groups[0].rows[0]), null);
  assert.deepEqual(historyQuery(UX), { kind: 'changes', node: UX }, 'the list "History N" opens (contract 3.3)');
  assert.deepEqual(newSource(UX), { id: UX, state: 'reading', answer: null, error: null, asking: null, open: null, history: { state: 'waiting', total: null, error: null, asking: null } });
});

test('the parts of the Source lens: own, through a file, approximate, in that order with their lines; 20 document groups in all whatever the answer carries', () => {
  assert.deepEqual(SOURCE_PARTS, values.parts);
  assert.deepEqual(SECTION_STATES, values.sectionStates);
  assert.deepEqual(Object.keys(SECTION_MARK), values.sectionStates, 'a symbol a state; its word stands beside it');
  assert.equal(new Set(Object.values(SECTION_MARK)).size, SECTION_STATES.length);
  assert.deepEqual(SOURCE_CAPS, { groupRows: values.groupRows, groupsMax: values.groupsMax, batchGroupsMax: values.batchGroupsMax });
  assert.deepEqual(lensParts(TWO.lens).map(({ name, line, groups, leftOut }) => [name, line, groups.length, leftOut]), [['own', 'solid', 1, 0], ['file', 'solid', 1, 0]], 'a part that is null is none');
  const approximate = sample('source', 'an approximate Node').result.lens;
  assert.deepEqual(lensParts(approximate).map(({ name, line }) => [name, line]), [['own', 'solid'], ['file', 'solid'], ['approximate', 'dashed']]);
  const group = TWO.lens.own.groups[0];
  const many = (n) => ({ sections: n * 2, documents: n, groups: Array.from({ length: n }, (_, i) => ({ ...group, document: { ...group.document, id: `f_${String(i).padStart(16, '0')}` } })) });
  const wide = { ...TWO.lens, own: many(15), file: many(15) };
  assert.deepEqual(lensParts(wide).map(({ name, groups, leftOut }) => [name, groups.length, leftOut]), [['own', 15, 0], ['file', 5, 10]], 'own first, then through a file: 20 groups');
  assert.deepEqual(lensParts({ ...wide, own: many(25) }).map(({ name, groups, leftOut }) => [name, groups.length, leftOut]), [['own', 20, 5], ['file', 0, 15]]);
});

// --- the card's two lines ---------------------------------------------------------------------------------

test('the card\'s lines are asked after the Node\'s answer is drawn and never for a Node that was left; the number of its history after them', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(focusAddress(UX));
  assert.deepEqual(page.srv.sources, [], 'nothing of the source before the Node');
  assert.equal(line(page), null);
  // The viewer goes on to another Node before the answer comes: the first is never asked.
  await page.open(focusAddress(API));
  await page.srv.release(0);
  assert.deepEqual(page.srv.sources, []);
  page.srv.holdSource();
  await page.srv.free();
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/node/${API}/source`]);
  // Its lines hold their place on the card while they are read; the rest of the card is drawn.
  assert.equal(page.title().textContent, '출고 지시 API');
  assert.equal(line(page).dataset.state, 'reading');
  assert.equal(line(page).textContent, C.reading);
  assert.ok(page.root.querySelector('.fx-card .fx-verdict') && page.root.querySelector('.fx-card .fx-ladder'));
  const card = page.root.querySelector('.fx-card');
  assert.ok(card.childNodes[card.childNodes.length - 1] === line(page), 'the lines are the card\'s last part: nothing above them moves when they come');
  await page.srv.releaseSource(0);
  // The lines are here; the number of the history is asked only now, and "…" stands for it until it comes.
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/node/${API}/source`, HISTORY(API)]);
  assert.equal(line(page).dataset.state, 'source');
  assert.equal(hist(page).textContent, LAST.historyReading);
  assert.equal(hist(page).localName, 'span', 'no number, and nothing to press');
  await page.srv.freeSource();
  assert.equal(hist(page).textContent, LAST.historyOpen(3));
  assert.deepEqual(page.srv.order, [`/api/focus/node/${UX}`, `/api/focus/node/${API}`, `/api/focus/node/${API}/reach?dir=down`, `/api/focus/node/${API}/reach?dir=up`,
    `/api/focus/node/${API}/source`, HISTORY(API)]);
  page.done();
});

test('the source line in each state of the contract, in its words: the input batch, the first document and +N, how it is cited', async (t) => {
  // A batch of the ledger made the Node: the batch, the first of its 4 documents and the 3 others, exact citations.
  let page = mount(t);
  answerAs(page, 'a Node of two batches', (result) => { result.line.documents.total = 4; });
  await page.open(focusAddress(UX));
  assert.equal(srcLine(page).textContent, `${C.head} ${C.batch} b_one · DESIGN.md ${C.more(3)} · ${C.citation.exact}`);
  assert.equal(page.act('srcbatch')[0].getAttribute('title'), C.batchTitle('b_one', O.batchState.reflected), 'the batch\'s state is in its title');
  assert.equal(page.root.querySelector('.fx-srcline .fx-more').localName, 'span', '+N is text: input batch Focus names every document');
  assert.equal(page.root.querySelector('.fx-srcline .fx-more').getAttribute('title'), C.moreTitle(3));
  page.done();
  // The document the line names is the server's first, the one the Node cites (rules/front.md of a batch whose first
  // path is rules/api.md), with the server's citation word; the page does not choose another of the batch.
  page = mount(t);
  const second = answerAs(page, 'a Node that cites the second document of its batch');
  await page.open(focusAddress(UX));
  assert.equal(second.line.documents.first.path, 'rules/front.md');
  assert.equal(srcLine(page).textContent, `${C.head} ${C.batch} ${second.line.batch.id} · rules/front.md ${C.more(2)} · ${C.citation.exact}`);
  await page.press(page.act('srcdoc')[0]);
  assert.equal(page.nav.read(), otherAddress('doc', second.line.documents.first.id), 'the document the line names opens');
  page.done();
  // One document: no +N. Approximate, and cited nowhere, in words.
  for (const [citation, words] of [['approximate', C.citation.approximate], ['none', C.citation.none]]) {
    page = mount(t);
    answerAs(page, 'a Node of two batches', (result) => { result.line.citation = citation; });
    await page.open(focusAddress(UX));
    assert.equal(srcLine(page).textContent, `${C.head} ${C.batch} b_one · DESIGN.md · ${words}`);
    page.done();
  }
  // No batch of this ledger made it: the ledger's revision, and the ChangeSet that created the Node.
  page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a Node outside the ledger');
  await page.open(focusAddress(UX));
  const outside = sample('source', 'a Node outside the ledger').result;
  assert.equal(srcLine(page).textContent, `${C.notFromLedger(outside.ledger.revision)} · ${C.created} ${outside.line.change.id}`);
  assert.equal(line(page).dataset.state, 'not_from_ledger');
  page.done();
  // ... and no ChangeSet record of the model created it (only a journal copy is left): other words, no ChangeSet to name.
  page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a Node whose record is a journal copy');
  await page.open(focusAddress(UX, 'source'));
  const copy = sample('source', 'a Node whose record is a journal copy').result;
  assert.equal(srcLine(page).textContent, C.noRecord(copy.ledger.revision));
  assert.equal(page.act('srcchange').length, 0);
  assert.ok(lens(page).textContent.includes(C.noRecord(copy.ledger.revision)) && !lens(page).textContent.includes(C.notFromLedger(copy.ledger.revision)), 'the lens says the same');
  assert.deepEqual(page.srv.faults, []);
  page.done();
  // A server without a ledger: the line that starts it with one, as a command to copy.
  page = mount(t);
  page.srv.source.ledger = 'none';
  await page.open(focusAddress(UX));
  const none = sample('source', 'without a ledger: a Node of two batches').result;
  assert.ok(srcLine(page).textContent.startsWith(`${C.noLedger} inspan gui --ledger`), srcLine(page).textContent);
  assert.ok(srcLine(page).querySelector('.cli'), 'the start line is a command to copy');
  assert.ok(srcLine(page).textContent.includes(EN.restartFirst), 'run once this server is stopped');
  assert.ok(srcLine(page).textContent.endsWith(` · ${C.created} ${none.line.change.id}`));
  assert.ok(!srcLine(page).textContent.includes(C.citation.exact) && !srcLine(page).textContent.includes(' 0'), 'no citation and no 0 where the ledger says nothing');
  page.done();
  // A ledger that cannot be read: its message.
  page = mount(t);
  page.srv.source.ledger = 'unreadable';
  await page.open(focusAddress(UX));
  const unreadable = sample('source', 'a ledger that cannot be read').result;
  assert.ok(srcLine(page).textContent.startsWith(C.unreadable(unreadable.line.error.message)));
  assert.equal(line(page).dataset.state, 'ledger_unreadable');
  page.done();
});

test('the batch, the document and the ChangeSets of the card open their screens as new entries; Back returns to the Node', async (t) => {
  const page = mount(t);
  const last = sample('change', 'a ChangeSet of a batch'); // the history of the stand-in has the ChangeSet that last wrote the record
  Object.assign(last.result.target, { id: TWO.last.change.id });
  last.gui.snapshotHash = WHOLE.gui.snapshotHash;
  page.srv.source.answers.set(`change/${TWO.last.change.id}`, last);
  await page.open(focusAddress(UX));
  const cases = [['srcbatch', otherAddress('batch', 'b_one'), 'b_one'], ['srcdoc', otherAddress('doc', TWO.line.documents.first.id), 'DESIGN.md'],
    ['lastchange', otherAddress('change', TWO.last.change.id), TWO.last.change.id]];
  for (const [act, address, title] of cases) {
    const from = page.nav.at;
    await page.press(page.act(act)[0]);
    assert.equal(page.nav.read(), address, act);
    assert.deepEqual([page.nav.at, page.nav.entries.length], [from + 1, from + 2], 'one new entry');
    assert.equal(page.title().textContent, title);
    same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the new heading');
    assert.equal(page.calls.targets.at(-1), null, 'the details show no Node');
    await page.back();
    assert.equal(page.nav.read(), focusAddress(UX));
    assert.equal(page.title().textContent, WHOLE.result.target.title);
  }
  page.done();
});

test('the last-ChangeSet line: the ChangeSet that last wrote the record, its action and approval in words, and "History N ›" opening the list whose total is N', async (t) => {
  let page = mount(t);
  page.srv.source.histories.set(UX, 7);
  await page.open(focusAddress(UX));
  const { change, approval } = TWO.last;
  assert.equal(lastLine(page).textContent, `${LAST.head} ${change.id} · ${S.focus.action[change.action]} · ${approvalWords(approval)} · ${LAST.historyOpen(7)}`);
  const number = page.act('history')[0];
  assert.equal(number.getAttribute('aria-label'), LAST.historyTitle(7));
  await page.press(number);
  assert.deepEqual(page.calls.lists, [{ kind: 'changes', node: UX }]);
  const list = await page.srv.request('/api/find', { params: { ...page.calls.lists[0] } });
  assert.equal(list.result.total, 7, 'the list it opens has as many entries as the number says');
  page.done();
  // A history of none: 0 as text. A number that could not be read: the way to the list without it.
  page = mount(t);
  page.srv.source.histories.set(UX, 0);
  await page.open(focusAddress(UX));
  assert.equal(hist(page).localName, 'span');
  assert.ok(lastLine(page).textContent.endsWith(` · ${LAST.history(0)}`));
  page.done();
  page = mount(t);
  page.srv.errors.set(`${UX}/changes`, { code: 'INTERNAL', message: 'down', status: 500 });
  await page.open(focusAddress(UX));
  assert.equal(page.act('history')[0].textContent, LAST.historyFailed);
  assert.deepEqual(page.calls.failures, ['INTERNAL']);
  await page.press(page.act('history')[0]);
  assert.deepEqual(page.calls.lists, [{ kind: 'changes', node: UX }]);
  page.done();
  // No committed entry wrote the record, and an approval that was not required.
  page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a Node of the fixture');
  await page.open(focusAddress(UX));
  assert.ok(lastLine(page).textContent.startsWith(`${LAST.none} · `));
  page.done();
  page = mount(t);
  answerAs(page, 'a Node of two batches', (result) => { result.last.approval = { status: 'not_required', approvedBy: null, approvedAt: null, approvedVia: null }; });
  await page.open(focusAddress(UX));
  assert.ok(lastLine(page).textContent.includes(` · ${S.focus.approval.status.not_required} · `));
  assert.deepEqual(page.srv.faults, ['result.last.approval.approvedBy is null; the samples have string', 'result.last.approval.approvedAt is null; the samples have string'],
    'the faults: the shape no sample of the source route shows (contract 3.2 names `not_required`)');
});

test('a history that cannot be read says its message in the last line; the rest of the card stays', async (t) => {
  const page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a history that cannot be read');
  await page.open(focusAddress(UX));
  const { last } = sample('source', 'a history that cannot be read').result;
  assert.ok(lastLine(page).textContent.startsWith(`${LAST.failed(last.error.message)} · `));
  assert.equal(page.act('lastchange').length, 0);
  assert.equal(srcLine(page).textContent.split(' · ')[0], `${C.head} ${C.batch} b_one`);
  assert.deepEqual(page.srv.faults, []);
});

test('a source that cannot be read says so in one line with [Try again]; the rest of the card stays, and the retry asks it alone', async (t) => {
  const page = mount(t);
  page.srv.errors.set(`${UX}/source`, { code: 'INTERNAL', message: 'boom', status: 500 });
  await page.open(focusAddress(UX));
  const failed = line(page);
  assert.ok(failed.classList.contains('fx-lfail'));
  assert.equal(failed.getAttribute('role'), 'alert');
  assert.ok(failed.textContent.startsWith(`${C.failed} INTERNAL`));
  assert.ok(page.root.querySelector('.fx-card .fx-verdict') && page.root.querySelectorAll('.fx-lpart[data-state=shown]').length === 2, 'the card and its ladders stay');
  assert.deepEqual(page.calls.failures, ['INTERNAL']);
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/node/${UX}/source`], 'no history is asked for a source that failed');
  page.srv.errors.delete(`${UX}/source`);
  const asked = page.srv.asked.length;
  await page.press(page.act('srcretry')[0]);
  assert.equal(line(page).dataset.state, 'source');
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/node/${UX}/source`, `/api/focus/node/${UX}/source`, HISTORY(UX)]);
  assert.equal(page.srv.asked.length, asked, 'nothing else is asked again');
  same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the card\'s heading');
  page.done();
});

test('a late answer of the source or of the history does nothing: of a Node walked away from, or of the reading before "model changed"', async (t) => {
  const page = mount(t);
  page.srv.holdSource();
  await page.open(focusAddress(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.screen.target, API);
  const told = [page.calls.snapshots.length, page.calls.failures.length];
  page.srv.errors.set(`${API}/source`, { code: 'INTERNAL', status: 500 });
  await page.srv.releaseSource(0); // UX-011's source comes now
  assert.equal(line(page).dataset.state, 'reading', 'it is not API-001\'s');
  assert.deepEqual([page.calls.snapshots.length, page.calls.failures.length], told, 'a dropped answer names no snapshot');
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/node/${UX}/source`, `/api/focus/node/${API}/source`], 'and asks no history');
  page.srv.errors.delete(`${API}/source`);
  await page.srv.releaseSource(0);
  assert.equal(line(page).dataset.state, 'source');
  // The history of a Node left: dropped too.
  await page.press(page.act('row', page.group('down', 'L4'))[0] || page.act('step', page.bar)[0]);
  const left = page.screen.target;
  assert.notEqual(left, API);
  const named = page.calls.snapshots.length;
  await page.srv.releaseSource(0); // API-001's history
  assert.equal(page.calls.snapshots.length, named, 'the history of a Node left names no snapshot');
  assert.equal(page.screen.source.id, left);
  assert.equal(page.screen.source.history.state, 'waiting');
  await page.srv.freeSource();
  assert.equal(hist(page).textContent, LAST.historyOpen(3));
  page.done();
  // "model changed": the source on its way is dropped, and asked anew once the Node's new answer is drawn.
  const again = mount(t);
  again.srv.holdSource();
  await again.open(focusAddress(UX));
  again.screen.reload();
  await settled();
  assert.deepEqual(again.srv.sourcePaths(), [`/api/focus/node/${UX}/source`, `/api/focus/node/${UX}/source`]);
  again.srv.errors.set(`${UX}/source`, { code: 'INTERNAL', status: 500 });
  await again.srv.releaseSource(0); // the answer of the reading before fails: nothing is said of it
  assert.equal(line(again).dataset.state, 'reading');
  assert.deepEqual(again.calls.failures, []);
  again.srv.errors.delete(`${UX}/source`);
  await again.srv.freeSource();
  assert.equal(line(again).dataset.state, 'source');
  assert.equal(hist(again).textContent, LAST.historyOpen(3));
  assert.equal(again.srv.sourcePaths().filter((path) => path === HISTORY(UX)).length, 1, 'one history, of the new answer');
  again.done();
});

test('an answer of the source made from another snapshot lights "model changed", as the Node\'s own answer does', async (t) => {
  const page = home.mount(t, { hash: focusAddress(UX) });
  await page.read();
  assert.equal(page.changed.hidden, true);
  const other = sourceOf(TARGET);
  other.gui.snapshotHash = 'c'.repeat(64);
  page.p1.source.answers.set(`source/${UX}`, other);
  await page.open(focusAddress(API));
  assert.equal(page.changed.hidden, true, 'API-001\'s source is of the snapshot the page stands on');
  await page.open(focusAddress(UX));
  assert.equal(page.focusRoot.querySelector('.fx-card .fx-src').dataset.state, 'source');
  assert.equal(page.changed.hidden, false, 'the source of UX-011 was made from another snapshot');
  page.done();
});

// --- the Source lens ----------------------------------------------------------------------------------------

test('the Source lens: the last lens of every Node, its own address, drawn from the answer the card asked; Back returns and asks nothing', async (t) => {
  const page = mount(t);
  await page.open(focusAddress(UX));
  assert.deepEqual(tabs(page.root).map((tab) => tab.dataset.at), ['connections', 'down', 'up', 'source']);
  assert.equal(tabs(page.root).at(-1).textContent, S.focus.lens.name.source);
  assert.equal(tabs(page.root).at(-1).getAttribute('title'), S.focus.lens.title.source);
  const asked = page.srv.order.length;
  await page.press(tabs(page.root).at(-1));
  assert.deepEqual(page.nav.hashes(), ['', focusAddress(UX), focusAddress(UX, 'source')]);
  assert.equal(page.srv.order.length, asked, 'the lens asks nothing: the answer of the card is its body');
  assert.equal(onTab(page.root).dataset.at, 'source');
  same(page.dom.document.activeElement, page.title());
  assert.ok(page.root.querySelector('.fx-cols.source .fx-target .fx-src'), 'the card beside the lens, with its lines');
  const box = lens(page);
  assert.equal(box.dataset.state, 'shown');
  assert.equal(box.querySelector('h4').textContent, L.head);
  assert.equal(box.querySelector('.fx-ledger').textContent, O.ledger(TWO.ledger.revision, TWO.ledger.path));
  // The parts: the Node's own citations, then those through a file, each by document, solid lines.
  assert.deepEqual([...box.querySelectorAll('.fx-spart')].map((part) => part.dataset.part), ['own', 'file']);
  assert.equal(box.querySelector('.fx-spart[data-part=own] h5').textContent, `${L.part.own} ${L.partCount(2, 1)}`);
  const doc = TWO.lens.own.groups[0].document;
  const group = box.querySelector(`.fx-fgroup[data-key=own/${doc.id}]`);
  assert.equal(group.querySelector('h6').textContent, `${doc.path} 2`);
  assert.equal(group.querySelector('.fx-line').className, 'fx-line solid');
  assert.deepEqual(texts(group.querySelectorAll('.fx-sec')), TWO.lens.own.groups[0].rows.map((row) => `${SECTION_MARK[row.state]}${O.sectionState[row.state]}${row.heading}${O.others(row.others)}`));
  assert.deepEqual(group.querySelectorAll('.fx-sec .fx-title').map((el) => el.getAttribute('title')), TWO.lens.own.groups[0].rows.map((row) => (row.wholeFile ? O.wholeFile : row.heading)),
    'a heading cut to its cell is whole in its title (browser-use-2)');
  assert.equal(group.querySelectorAll('button.fx-row').length, 0, 'a section has no screen: its row is text');
  // The batches that name the Node (the creating one first, said in words), the ChangeSet that created it, the questions of its batch.
  assert.deepEqual(texts(box.querySelectorAll('.fx-sbatches .fx-row')), [`b_one${O.batchState.reflected}${L.creating}`, `b_two${O.batchState.reflected}`]);
  assert.equal(box.querySelector('.fx-screated').textContent, `${L.createdBy} ${TWO.line.change.id}`);
  assert.equal(box.querySelector('.fx-squestions h5').textContent, `${L.questions} 2 · ${O.blockingCount(1)}`);
  assert.deepEqual(texts(box.querySelectorAll('.fx-squestions .fx-qb')), [O.blocking, O.notBlocking]);
  assert.deepEqual(page.act('allq'), [], 'every question is on screen');
  // Back to Connections, and Forward to the lens: nothing is asked.
  await page.back();
  assert.equal(onTab(page.root).dataset.at, 'connections');
  await page.back(1);
  assert.equal(onTab(page.root).dataset.at, 'source');
  assert.equal(page.srv.order.length, asked);
  page.done();
});

test('the rows of the Source lens open the screens of a document, an input batch and a ChangeSet; the questions open their list, whose total is the lens\'s', async (t) => {
  const page = mount(t);
  answerAs(page, 'a Node of two batches', (result) => { result.lens.questions.total = 9; });
  await page.open(focusAddress(UX, 'source'));
  const doc = TWO.lens.own.groups[0].document;
  for (const [el, address] of [[() => at(page, 'odoc', `own/${doc.id}`), otherAddress('doc', doc.id)], [() => page.act('sbatch')[1], otherAddress('batch', 'b_two')],
    [() => page.act('lchange')[0], otherAddress('change', TWO.line.change.id)]]) {
    await page.press(el());
    assert.equal(page.nav.read(), address);
    await page.back();
    assert.equal(onTab(page.root).dataset.at, 'source');
  }
  const [all] = page.act('allq');
  assert.equal(all.textContent, L.allQuestions(9));
  assert.equal(all.getAttribute('aria-label'), L.allQuestionsName(9), 'named by what it counts, its visible words first (page-truth-3)');
  assert.ok(L.allQuestionsName(9).startsWith(L.allQuestions(9).replace(' ›', '')));
  await page.press(all);
  assert.deepEqual(page.calls.lists, [{ kind: 'questions', batch: 'b_one' }]);
  page.done();
});

test('a reload at the Source lens\'s address opens it, read from the start, and the bar by keyboard reaches it', async (t) => {
  const page = mount(t, { hash: focusAddress(UX, 'source') });
  await page.open();
  assert.equal(onTab(page.root).dataset.at, 'source');
  assert.equal(page.nav.read(), focusAddress(UX, 'source'));
  assert.deepEqual(page.srv.order, [`/api/focus/node/${UX}`, `/api/focus/node/${UX}/reach?dir=down`, `/api/focus/node/${UX}/reach?dir=up`, `/api/focus/node/${UX}/source`, HISTORY(UX)]);
  assert.equal(lens(page).dataset.state, 'shown');
  // While the source is read the lens says so, and its head is where the keyboard can go.
  const slow = mount(t, { hash: focusAddress(UX) });
  slow.srv.holdSource();
  await slow.open();
  const [first] = tabs(slow.root);
  first.focus();
  const end = { key: 'End', altKey: false, ctrlKey: false, metaKey: false, defaultPrevented: false, preventDefault() { end.defaultPrevented = true; }, target: first };
  first.listeners.keydown.forEach((listener) => listener(end));
  same(slow.dom.document.activeElement, tabs(slow.root).at(-1), 'End reaches the Source lens');
  await slow.press(slow.dom.document.activeElement);
  assert.equal(slow.nav.read(), focusAddress(UX, 'source'));
  assert.equal(lens(slow).dataset.state, 'reading');
  assert.equal(lens(slow).getAttribute('aria-busy'), 'true');
  await slow.srv.freeSource();
  assert.equal(lens(slow).dataset.state, 'shown');
  assert.equal(slow.live(), L.opened(slow.screen.stepName(slow.screen.trail[0])));
  slow.done();
  page.done();
});

test('a group of the Source lens shows 6 rows and opens at its group route into pages of 50 with the true total; a part with more documents than groups drawn opens all its sections', async (t) => {
  const page = mount(t);
  const doc = TWO.lens.own.groups[0].document;
  const row = TWO.lens.own.groups[0].rows[0];
  const rows = Array.from({ length: 60 }, (_, i) => ({ ...row, id: `sec_${String(i).padStart(16, '0')}`, heading: `설계 / ${i}` }));
  answerAs(page, 'a Node of two batches', (result) => {
    Object.assign(result.lens.own, { sections: 63, documents: 3 });
    Object.assign(result.lens.own.groups[0], { total: 60, rows: rows.slice(0, ROWS) });
  });
  page.srv.source.pages.set(`sourceGroup/${UX}/own/${doc.id}`, rows);
  await page.open(focusAddress(UX, 'source'));
  const key = `own/${doc.id}`;
  const group = () => page.root.querySelector(`.fx-fgroup[data-key=${key}]`);
  assert.equal(group().querySelectorAll('.fx-sec').length, ROWS);
  const more = at(page, 'fmore', key);
  assert.equal(more.textContent, G.more(54));
  await page.press(more);
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/node/${UX}/source/group?part=own&document=${doc.id}&offset=0&limit=${PAGE}`);
  assert.equal(group().querySelectorAll('.fx-sec').length, PAGE);
  assert.equal(group().querySelector('.fx-pager .sub').textContent, G.range(1, PAGE, 60), 'the true total');
  same(page.dom.document.activeElement, group().querySelector('[data-act=frows]'), 'the keyboard goes to the rows');
  await page.press(at(page, 'fnext', key));
  assert.equal(group().querySelectorAll('.fx-sec').length, 10);
  assert.equal(group().querySelector('.fx-pager .sub').textContent, G.range(51, 60, 60));
  await page.press(at(page, 'fclose', key));
  assert.equal(group().querySelectorAll('.fx-sec').length, ROWS);
  same(page.dom.document.activeElement, at(page, 'fmore', key), 'Fold gives the keyboard back to +N');
  // The part has 3 documents and the lens drew 1: the way to every section of the part, whose rows name their document.
  const part = page.root.querySelector('.fx-fgroup[data-key=own]');
  assert.equal(part.querySelector('h6').textContent, `${L.every(L.part.own)} 63`);
  assert.ok(part.textContent.includes(O.leftOut(2)));
  await page.press(at(page, 'fmore', 'own'));
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/node/${UX}/source/group?part=own&offset=0&limit=${PAGE}`);
  assert.equal(page.root.querySelector(`.fx-fgroup[data-key=${key}]`).querySelectorAll('.fx-sec').length, ROWS, 'one group is open at a time: the other folded');
  const docs = page.act('odoc', page.root.querySelector('.fx-fgroup[data-key=own]'));
  assert.ok(docs.length > 0 && docs.every((el) => el.textContent === doc.path));
  await page.press(docs[0]);
  assert.equal(page.nav.read(), otherAddress('doc', doc.id));
  page.done();
});

test('the Source lens of an approximate Node: a dashed line, the batch that made it, and the closest heading as a guess', async (t) => {
  const page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'an approximate Node');
  await page.open(focusAddress(UX, 'source'));
  const { approximate } = sample('source', 'an approximate Node').result.lens;
  const box = lens(page);
  assert.deepEqual([...box.querySelectorAll('.fx-spart')].map((part) => part.dataset.part), ['approximate'], 'the parts without a section are not drawn');
  const part = box.querySelector('.fx-spart[data-part=approximate]');
  assert.equal(part.querySelector('.fx-line').className, 'fx-line dashed');
  assert.ok(part.querySelector('p.note').textContent.startsWith(O.line.dashed));
  assert.ok(part.querySelector('p.note').textContent.includes(`${L.origin} ${approximate.batch}`) && part.textContent.includes(L.noBest));
  assert.equal(part.querySelectorAll('.fx-sec .pill').length, 0, 'every row has best false: none is marked');
  await page.press(page.act('sorigin')[0]);
  assert.equal(page.nav.read(), otherAddress('batch', approximate.batch));
  page.done();
  // The closest heading, when the map gives one: its score in words, its row marked, here and at the group route.
  const best = mount(t);
  best.srv.source.sourceSamples.set(UX, 'a ledger at the limits: an approximate Node with a best section');
  await best.open(focusAddress(UX, 'source'));
  const guess = sample('source', 'a ledger at the limits: an approximate Node with a best section').result.lens.approximate;
  assert.ok(lens(best).textContent.includes(L.bestNote(guess.score)));
  const [doc] = guess.groups;
  const rows = [...lens(best).querySelectorAll(`.fx-fgroup[data-key="approximate/${doc.document.id}"] .fx-sec`)];
  const marked = rows.flatMap((row, i) => ([...row.querySelectorAll('.pill')].some((pill) => pill.textContent === L.best) ? [i] : []));
  assert.deepEqual(marked, doc.rows.flatMap((row, i) => (row.best ? [i] : [])));
  assert.equal(marked.length, 1, 'one row is the closest heading');
  assert.deepEqual(best.srv.faults, []);
});

test('the Source lens without a ledger: the start line and the ChangeSet that created the Node; a ledger that cannot be read: why; a Node of no batch: none', async (t) => {
  let page = mount(t);
  page.srv.source.ledger = 'none';
  await page.open(focusAddress(UX, 'source'));
  let box = lens(page);
  assert.equal(box.querySelector('.fx-rempty').textContent, C.noLedger);
  assert.ok(box.querySelector('.fl-cli .cli').textContent.startsWith('inspan gui --ledger'));
  assert.equal(page.act('lchange').length, 1);
  assert.equal(box.querySelectorAll('.fx-spart, .fx-sbatches, .fx-squestions').length, 0, 'nothing of the ledger, and no 0 for it');
  assert.ok(page.root.querySelector('.fx-card .fx-lastline'), 'the rest of the screen stays');
  page.done();
  page = mount(t);
  page.srv.source.ledger = 'unreadable';
  await page.open(focusAddress(UX, 'source'));
  assert.equal(lens(page).querySelector('.fx-rempty').textContent, C.unreadable(sample('source', 'a ledger that cannot be read').result.line.error.message));
  page.done();
  page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a Node outside the ledger');
  await page.open(focusAddress(UX, 'source'));
  box = lens(page);
  assert.ok(box.textContent.includes(C.notFromLedger(sample('source', 'a Node outside the ledger').result.ledger.revision)) && box.textContent.includes(L.noSections) && box.textContent.includes(L.noBatches) && box.textContent.includes(L.noQuestions));
  assert.ok(box.querySelector('.fx-sbatches h5').textContent.endsWith(' 0'));
  page.done();
});

test('a Source lens that cannot be read: the error and [Try again], which keeps the keyboard at the head of the lens', async (t) => {
  const page = mount(t);
  page.srv.errors.set(`${UX}/source`, { code: 'INTERNAL', message: 'boom', status: 500 });
  await page.open(focusAddress(UX, 'source'));
  assert.equal(lens(page).dataset.state, 'failed');
  assert.ok(lens(page).querySelector('.error'));
  page.srv.errors.delete(`${UX}/source`);
  await page.press(page.act('slretry')[0]);
  assert.equal(lens(page).dataset.state, 'shown');
  same(page.dom.document.activeElement, page.root.querySelector('[data-act=srchead]'));
  page.done();
});

test('the Source lens holds its caps whatever the answer carries: 20 document groups, 6 rows a group, 6 batches, 6 questions; its ways on name the answer\'s totals, and a cut is said', async (t) => {
  const page = mount(t);
  const group = TWO.lens.own.groups[0];
  const row = group.rows[0];
  answerAs(page, 'a Node of two batches', (result) => {
    const groups = Array.from({ length: 25 }, (_, i) => ({ ...group, document: { ...group.document, id: `f_${String(i).padStart(16, '0')}` }, total: 9,
      rows: Array.from({ length: 9 }, (__, r) => ({ ...row, id: `sec_${i}_${r}` })) }));
    result.lens.own = { sections: 225, documents: 25, groups };
    result.lens.batches = { total: 9, rows: Array.from({ length: 9 }, (_, i) => ({ id: `b_${i}`, state: 'reflected', creating: i === 0 })) };
    result.lens.questions = { total: 12, blocking: 0, rows: Array.from({ length: 9 }, (_, i) => ({ id: `q_${i}`, batchId: 'b_one', blocking: false, text: `question ${i}` })) };
    result.cut = { rows: 3, chars: 24 };
  });
  await page.open(focusAddress(UX, 'source'));
  const box = lens(page);
  const groups = [...box.querySelectorAll('.fx-spart .fx-fgroup')].filter((el) => el.dataset.key.includes('/'));
  assert.equal(groups.length, values.groupsMax, '20 document groups in all: own takes them, file gets none');
  assert.equal(box.querySelectorAll('.fx-line').length, values.groupsMax, 'at most 20 lines: the way to every section of a part draws none (browser-truth-2)');
  assert.equal(box.querySelector('.fx-fgroup[data-key=own] .fx-line'), null);
  for (const el of groups) assert.equal(el.querySelectorAll('.fx-sec').length, values.groupRows);
  assert.equal(at(page, 'fmore', groups[0].dataset.key).textContent, G.more(9 - values.groupRows), '+N of the group\'s total');
  assert.equal(at(page, 'fmore', 'own').textContent, G.more(225), 'the way to every section of the part');
  assert.equal(box.querySelectorAll('.fx-sbatches .fx-row').length, ROWS);
  assert.ok(box.querySelector('.fx-sbatches').textContent.includes(O.moreRows(3)));
  assert.equal(box.querySelectorAll('.fx-squestions .fx-q').length, ROWS);
  assert.equal(page.act('allq')[0].textContent, L.allQuestions(12));
  assert.equal(box.querySelector('.fx-cut').textContent, ledgerCutWords({ rows: 3, chars: 24 }).join(' '));
  overCap(page);
});

test('a cut answer of the source as the server gives it: 20 document groups of the part\'s 30, the way to every section, the cut in words', async (t) => {
  const page = mount(t);
  page.srv.source.sourceSamples.set(UX, 'a ledger at the limits: a Node cited from 30 documents');
  await page.open(focusAddress(UX, 'source'));
  const wide = sample('source', 'a ledger at the limits: a Node cited from 30 documents').result;
  const box = lens(page);
  const groups = [...box.querySelectorAll('.fx-spart .fx-fgroup')].filter((el) => el.dataset.key.includes('/'));
  assert.equal(groups.length, values.groupsMax);
  assert.ok(box.querySelectorAll('.fx-line').length <= values.groupsMax, 'at most 20 lines on the page (browser-truth-2)');
  assert.ok(box.querySelector('.fx-fgroup[data-key=own]').textContent.includes(O.leftOut(30 - values.groupsMax)));
  assert.equal(at(page, 'fmore', 'own').textContent, G.more(30));
  assert.equal(box.querySelector('.fx-cut').textContent, ledgerCutWords(wide.cut).join(' '));
  assert.equal(at(page, 'fmore', groups[0].dataset.key).textContent, G.whole, 'a group of one section, cut: the way to its whole text');
  // A section row counts the other Nodes made from it, and the questions head counts all the batch's questions
  // the server counted, not the rows it sent.
  const [first] = wide.lens.own.groups;
  assert.ok(first.rows.every((row) => row.others > 0));
  assert.deepEqual(texts(box.querySelector(`.fx-fgroup[data-key="own/${first.document.id}"]`).querySelectorAll('.fx-sec')),
    first.rows.map((row) => `${SECTION_MARK[row.state]}${O.sectionState[row.state]}${row.heading}${O.others(row.others)}`));
  const { questions } = wide.lens;
  assert.ok(questions.total > questions.rows.length);
  assert.equal(box.querySelector('.fx-squestions h5').textContent, `${L.questions} ${questions.total}${questions.blocking ? ` · ${O.blockingCount(questions.blocking)}` : ''}`);
  // The group of one document opens at the route narrowed to it, as the server answers it.
  await page.press(at(page, 'fmore', `own/${first.document.id}`));
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/node/${UX}/source/group?part=own&document=${first.document.id}&offset=0&limit=${PAGE}`);
  assert.equal(lens(page).querySelector(`.fx-fgroup[data-key="own/${first.document.id}"] .fx-pager .sub`).textContent, G.range(1, 1, 1));
  assert.deepEqual(page.srv.faults, []);
});

// --- the most a screen draws --------------------------------------------------------------------------------
// A row is every list item and table row of the screen (the path is in the bar, as on the page), a line a
// group's static line: a screen of the tab draws at most focusRows rows and groupsMax lines (docs/gui.md: 170
// and 20), also with a list opened into a page of 50.
const many = (n, make) => Array.from({ length: n }, (_, i) => make(i));
const pad = (n, width = 3) => String(n).padStart(width, '0');
const drawn = (page) => ({ rows: page.all('li').length + page.all('tbody tr').length, lines: page.all('.fx-line').length });
const within = (page, words) => {
  const { rows, lines } = drawn(page);
  assert.ok(rows <= values.focusRows, `${words}: ${rows} rows`);
  assert.ok(lines <= values.groupsMax, `${words}: ${lines} lines`);
  return rows;
};

test('the rows the closed lists draw while a list is open into a page: the page whole, the others in order while 170 has room', () => {
  assert.equal(SCREEN_ROWS, values.focusRows);
  const lists = many(20, (i) => [`g${i}`, ROWS]);
  const page = (key, n) => ({ key, page: { rows: many(n, String) } });
  assert.deepEqual([...fitRows(lists, null, 12).values()], many(20, () => ROWS), 'nothing open: every list its rows');
  assert.deepEqual([...fitRows(lists, { key: 'g0', page: null }, 12).values()], many(20, () => ROWS), 'its page on its way: its rows stay');
  assert.deepEqual([...fitRows(lists, page('g0', 9), 12).values()], many(20, () => ROWS), 'a page of 9 leaves room for all');
  assert.deepEqual([...fitRows(lists, page('g0', 60), 12).values()], [...many(19, () => ROWS), 0], 'a page of 50: the last group gives its 6');
  assert.equal([...fitRows(lists, page('g0', 60), 12).values()].slice(1).reduce((sum, n) => sum + n, 0) + 12 + PAGE, SCREEN_ROWS, 'the open group is drawn as its page alone');
  assert.deepEqual([...fitRows(lists, page('every', 50), 12).values()], [...many(18, () => ROWS), 0, 0], 'a list past the groups: two give theirs');
  assert.deepEqual([...fitRows(lists, page('g0', 50), 15).values()], [...many(18, () => ROWS), 3, 0], 'fewer than 6 when that is the room');
});

test('the Source lens at its largest draws at most 170 rows and 20 lines, also with a document group or every section of a part opened into a page of 50', async (t) => {
  const page = mount(t, { bar: true });
  const [group] = TWO.lens.own.groups;
  const docs = many(values.groupsMax, (i) => ({ ...group.document, id: `f_${pad(i, 16)}`, path: `d${i}.md` }));
  const result = answerAs(page, 'a Node of two batches', (found) => {
    found.lens.own = { sections: 25 * 9, documents: 25, groups: docs.map((document, i) => ({ ...group, document, total: 9, rows: many(ROWS, (r) => ({ ...group.rows[0], id: `s${pad(i * 10 + r, 4)}`, heading: 'h' })) })) };
    found.lens.file = { sections: 0, documents: 0, groups: [] };
    found.lens.batches = { total: 9, rows: many(ROWS, (i) => ({ id: `b_${i}`, state: 'reflected', creating: i === 0 })) };
    found.lens.questions = { total: 9, blocking: 0, rows: many(ROWS, (i) => ({ id: `q_${i}`, batchId: found.line.batch.id, blocking: false, text: 'q' })) };
  });
  const key = (document) => `own/${document.id}`;
  for (const document of [docs[0], docs.at(-1)]) {
    page.srv.source.pages.set(`sourceGroup/${UX}/own/${document.id}`, many(60, (i) => ({ ...group.rows[0], id: `p${pad(i, 4)}` })));
  }
  page.srv.source.pages.set(`sourceGroup/${UX}/own`, many(60, (i) => ({ ...group.rows[0], id: `e${pad(i, 4)}`, document: { id: docs[0].id, path: docs[0].path } })));
  await page.open(focusAddress(UX, 'source'));
  const box = (where) => lens(page).querySelector(`.fx-fgroup[data-key="${where}"]`);
  const rowsOf = (where) => box(where).querySelectorAll('.fx-sec').length;
  const carried = ROWS * (values.groupsMax + 2); // 20 document groups, the batches and the questions
  assert.equal(within(page, 'closed'), carried, 'every row the answer carries is drawn');
  assert.equal(drawn(page).lines, values.groupsMax, 'one line a document group');
  assert.ok(result.lens.own.documents > values.groupsMax, 'a part with more documents than groups has the way to every section');
  // Opened: the page draws its 50 rows, the batches and the questions keep theirs, and the last groups give
  // what is over 170: each keeps its +N ▸, so that every row is a press away.
  const opened = async (where, words) => {
    await page.press(at(page, 'fmore', where));
    assert.equal(rowsOf(where), PAGE, words);
    const closed = where.includes('/') ? ROWS : 0;
    assert.ok(carried - closed + PAGE > values.focusRows, `${words}: every list whole would be over the cap`);
    assert.ok(within(page, words) >= values.focusRows - ROWS, `${words}: the screen is full`);
    assert.equal(drawn(page).lines, values.groupsMax, words);
    assert.equal(lens(page).querySelectorAll('.fx-sbatches li').length + lens(page).querySelectorAll('.fx-squestions li').length, 2 * ROWS, `${words}: the batches and the questions`);
    const short = docs.filter((document) => key(document) !== where && rowsOf(key(document)) < ROWS);
    assert.ok(short.length > 0, `${words}: a group gives its rows`);
    for (const document of short) assert.equal(at(page, 'fmore', key(document)).textContent, G.more(9 - rowsOf(key(document))), `${words}: ${document.path} keeps its way`);
    return short;
  };
  const [last] = (await opened(key(docs[0]), 'a document group opened')).slice(-1);
  assert.equal(last, docs.at(-1), 'the last group gives first');
  await opened(key(last), 'the group that gave its rows, opened');
  await opened('own', 'every section of the part opened');
  await page.press(at(page, 'fclose', 'own'));
  assert.equal(within(page, 'folded'), carried, 'folded: every group draws its rows again');
  page.done();
});

// --- strings ------------------------------------------------------------------------------------------------

test('the words of stage P4 are in both languages, the contract\'s lines word for word, "묶음" for the input batch, and every word is used', () => {
  const shape = (value) => (value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([key, part]) => [key, shape(part)])) : typeof value === 'function' ? `f${value.length}` : typeof value);
  for (const part of ['source', 'last', 'approval', 'srcLens', 'other', 'action']) assert.deepEqual(shape(KO.focus[part]), shape(EN.focus[part]), part);
  // The contract's words (source-contract.json 3.1, 3.2, 4.1, 5.1).
  const contract = [
    [EN.focus.source.notFromLedger(12), 'No input batch of this ledger (revision 12) made it: a manual Proposal, or a newer ledger revision'],
    [KO.focus.source.notFromLedger(12), '이 원장(판 12)의 묶음이 만들지 않았다: 수동 Proposal이거나 더 새 원장 판이다'],
    [`${EN.focus.source.noLedger} {cli}`, 'To see sources, restart the server with a ledger and an index: {cli}'],
    [`${KO.focus.source.noLedger} {cli}`, '출처를 보려면 원장과 색인을 주어 서버를 다시 시작한다: {cli}'],
    [EN.focus.source.unreadable('m'), 'The ledger or the index cannot be read: m'], [KO.focus.source.unreadable('m'), '원장이나 색인을 읽을 수 없다: m'],
    [`${EN.focus.source.head} ${EN.focus.source.batch} b · p ${EN.focus.source.more(2)} · c`, 'Source: input batch b · p +2 · c'],
    [`${KO.focus.source.head} ${KO.focus.source.batch} b · p ${KO.focus.source.more(2)} · c`, '출처: 묶음 b · p 외 2 · c'],
    [Object.values(EN.focus.source.citation).join('/'), 'exact citations/approximate/no citation'], [Object.values(KO.focus.source.citation).join('/'), '정확한 인용/추정/인용 없음'],
    [`${EN.focus.last.head} i · a · p`, 'ChangeSet that last wrote the record: i · a · p'], [`${KO.focus.last.head} i · a · p`, '기록을 마지막으로 쓴 ChangeSet: i · a · p'],
    [EN.focus.approval.approved('b', 'v', 't'), 'approved by b (v, t)'], [KO.focus.approval.approved('b', 'v', 't'), '승인: b, v, t'],
    [EN.focus.approval.status.not_required, 'approval not required'], [KO.focus.approval.status.not_required, '승인 필요 없음'],
    [EN.focus.other.ledger(12, '/l.json'), 'Ledger revision 12 (/l.json): the file the server was started with; restart it to read a newer revision.'],
    [KO.focus.other.ledger(12, '/l.json'), '원장 판 12 (/l.json): 서버를 시작할 때 정한 파일이다. 더 새 판을 보려면 서버를 다시 시작한다.'],
    [EN.focus.other.change.noHash, 'no request hash: no journal'], [KO.focus.other.change.noHash, '요청 해시 없음: 저널이 없다'],
    [EN.focus.last.history(4), 'History 4'], [KO.focus.last.history(4), '이력 4'],
    // Contract 3.1, 3.2, 4.3, 5.1.
    [EN.focus.source.noRecord(12), 'No input batch of this ledger (revision 12) made it: no ChangeSet record of the model created this Node'],
    [KO.focus.source.noRecord(12), '이 원장(판 12)의 묶음이 만들지 않았다: 이 Node를 만든 ChangeSet 기록이 모델에 없다'],
    [EN.focus.last.none, 'No committed ChangeSet wrote the record: the history has no journal of its writes'],
    [KO.focus.last.none, '기록을 쓴 committed ChangeSet이 없다: 이력에 그 쓰기의 저널이 없다'],
    [EN.focus.other.batch.historyError('m'), 'Execution state unknown: the history cannot be read (m)'],
    [KO.focus.other.batch.historyError('m'), '실행 상태를 알 수 없다: 이력을 읽을 수 없다(m)'],
    [EN.focus.other.change.groupsCut(2, 4).slice(0, '2 of 4 operation groups'.length), '2 of 4 operation groups'],
  ];
  for (const [said, wanted] of contract) assert.equal(said, wanted);
  assert.deepEqual([KO.focus.source.batch, KO.focus.other.kind.batch, KO.focus.srcLens.batches, KO.focus.other.doc.batches], ['묶음', '묶음', '묶음', '묶음']);
  assert.deepEqual([EN.focus.source.batch, EN.focus.other.kind.batch, EN.focus.srcLens.batches], ['input batch', 'Input batch', 'Input batches']);
  // "묶음" names the input batch alone in the words this stage adds: never a group. So the contract's "작업 묶음
  // {groupsTotal}개 중 {groups}개" (5.1) is "연산 그룹 …" here, as the screen calls an operation "연산".
  const added = JSON.stringify(['source', 'last', 'approval', 'srcLens', 'other', 'action'].map((part) => Object.values(KO.focus[part]).map(String)));
  assert.doesNotMatch(added, /묶음 대기|그룹 묶음|작업 묶음/);
  assert.ok(KO.focus.other.change.groupsCut(2, 4).startsWith('연산 그룹 4개 중 2개'));
  assert.deepEqual(Object.keys(KO.focus.other.batchState), values.batchStates);
  assert.deepEqual(Object.keys(KO.focus.other.execution), values.executions);
  assert.deepEqual(Object.keys(KO.focus.other.change.source), values.sources);
  assert.deepEqual(Object.keys(KO.focus.approval.status).sort(), values.approvals.slice().sort());
  assert.deepEqual(Object.keys(KO.focus.other.entity), values.entities);
  assert.deepEqual(Object.keys(KO.focus.action), values.actions);
  assert.deepEqual(Object.keys(KO.focus.other.sectionState), values.sectionStates);
  assert.deepEqual(Object.keys(KO.focus.source.citation), values.citations);
  // Every word of these groups is named by a module (after a dot: C.head, O.kind), as strings.test.mjs holds the others.
  const folder = new URL('../', import.meta.url);
  const code = readdirSync(folder).filter((name) => name.endsWith('.mjs') && !name.startsWith('strings.'))
    .map((name) => readFileSync(new URL(name, folder), 'utf8').split('\n').map((text) => text.replace(/(^|\s)\/\/.*$/, '')).join('\n')).join('\n');
  const used = (key) => new RegExp(`[.:"]${key}\\b`).test(code);
  const groups = { source: EN.focus.source, last: EN.focus.last, approval: EN.focus.approval, srcLens: EN.focus.srcLens, other: EN.focus.other, 'other.doc': EN.focus.other.doc,
    'other.batch': EN.focus.other.batch, 'other.change': EN.focus.other.change };
  for (const [name, group] of Object.entries(groups)) assert.deepEqual(Object.keys(group).filter((key) => !used(key)), [], `every word of focus.${name} is named`);
  for (const key of ['doc', 'noDoc', 'docFailed', 'docUnreadable']) assert.ok(used(key), `focus.file.${key}`);
});
