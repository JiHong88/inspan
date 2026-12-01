// The lists of the ledger and the history on the list screen (find.mjs, stage P4): documents, batches,
// questions and changes, on the stand-in DOM against a server that answers them as source-contract.json says
// (ledger-standin.mjs, made from the same Home answer as Home's launchers) and faults every request, value
// and field read the contract does not name.
import assert from 'node:assert/strict';
import test from 'node:test';

import { PAGE, VALUES, choicesOf, findAddress, findQuery, parseFindAddress, requestOf, titleOfQuery } from '../find.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { defaultLens } from '../wiring.mjs';
import { flushFocus, settled } from './fake-dom.mjs';
import { EMPTY, HOME, L6_ONLY, mount } from './home-standin.mjs';
import { CONTRACT, lensOf, requestFaults, sample } from './source-contract.mjs';

const { values } = CONTRACT;
const L = S.find.list;
const O = S.focus.other;
const KINDS = values.kinds; // documents, batches, questions, changes
const DOC = 'f_67de590179d9f40a'; // DESIGN.md of the samples: a document with batches and questions
const NODE = 'n_3df18d232d975b4c96353a6a5c3cc767'; // PRD-004 of the samples
const texts = (els) => els.map((el) => el.textContent);
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
const given = (query) => Object.fromEntries(Object.entries(query).filter(([, value]) => value !== null));
const launcher = (home, key) => home.result.launchers.find((entry) => entry.key === key);
const list = async (t, hash, options) => {
  const page = mount(t, { hash, ...options });
  await page.read();
  return page;
};
const total = (page) => page.findRoot.querySelector('.fl-total b').textContent;
const subject = (page) => page.findRoot.querySelector('.fl-subject');
const whyOf = (page, at = 0) => page.rows()[at].querySelector('.fl-why').textContent;
const cli = (page) => page.findRoot.querySelector('.fl-cli');
// Every narrowing of a list: each argument given or not (a batch, a document and a Node by an ID the
// stand-in has); the pair the contract refuses (every with node) names no list.
const ARGS = { documents: { every: ['true'] }, batches: { state: values.batchStates, document: [DOC] }, questions: { blocking: ['true', 'false'], batch: ['b_one'], document: [DOC] },
  changes: { every: ['true'], node: [NODE] } };
const narrowings = (kind) => Object.entries(ARGS[kind]).reduce((queries, [name, list]) => queries.flatMap((query) => [query, ...list.map((value) => ({ ...query, [name]: value }))]), [{ kind }]);

// --- addresses ----------------------------------------------------------------------------------------
test('each list of the ledger and the history has one address per narrowing, asks only what source-contract.json allows, and is named as the server names it', () => {
  for (const kind of KINDS) {
    for (const [name, answer] of Object.entries(CONTRACT.routes[kind].samples)) {
      const { query, offset } = answer.result;
      const asked = findQuery({ kind, ...query, offset });
      assert.deepEqual(asked, { kind, ...given(query), offset }, name);
      assert.deepEqual(parseFindAddress(findAddress(asked)), asked, name);
      assert.deepEqual(requestFaults('/api/find', requestOf(asked)), [], name);
      assert.equal(titleOfQuery(asked), answer.result.head.title, `${name}: the server's name of the list`);
    }
    for (const query of narrowings(kind)) {
      const asked = findQuery(query);
      if (query.every && query.node) {
        assert.equal(asked, null, 'every and node together name no list');
        assert.notDeepEqual(requestFaults('/api/find', { ...query, limit: PAGE }), [], 'the server refuses them as well');
        continue;
      }
      assert.ok(asked, JSON.stringify(query));
      const address = findAddress(asked);
      assert.deepEqual(parseFindAddress(address), asked, address);
      assert.deepEqual(requestOf(asked), { ...query, limit: PAGE }, address);
      assert.deepEqual(requestFaults('/api/find', requestOf(asked)), [], address);
      for (const strings of [EN, KO]) assert.ok(strings.find.list.title[titleOfQuery(asked)], `${address}: ${titleOfQuery(asked)} has words`);
    }
  }
  assert.equal(findAddress(findQuery({ kind: 'questions', document: DOC, batch: 'b_one', blocking: 'true' })), `#find/questions?blocking=true&batch=b_one&document=${DOC}`, 'the contract\'s order');
  assert.equal(findAddress({ kind: 'documents', every: 'true', offset: 100 }), '#find/documents?every=true&offset=100');
  // The narrowings each list offers on its screen: the contract's values, and an argument the list is narrowed to stays.
  assert.deepEqual(choicesOf(findQuery({ kind: 'documents' })).choices.map((choice) => choice.value), [null, 'true']);
  assert.deepEqual(choicesOf(findQuery({ kind: 'batches', document: DOC })).choices.map((choice) => choice.query),
    [null, ...values.batchStates].map((state) => ({ kind: 'batches', ...(state ? { state } : {}), document: DOC })));
  assert.deepEqual(choicesOf(findQuery({ kind: 'questions', batch: 'b_one' })).choices.map((choice) => findAddress(choice.query)),
    ['#find/questions?batch=b_one', '#find/questions?blocking=true&batch=b_one', '#find/questions?blocking=false&batch=b_one']);
  assert.deepEqual(choicesOf(findQuery({ kind: 'changes' })).choices.map((choice) => choice.value), [null, 'true']);
  assert.equal(choicesOf(findQuery({ kind: 'changes', node: NODE })), null, 'the history of a Node holds every entry that names it: nothing to narrow');
});

const REFUSED = ['#find/documents?every=false', '#find/documents?every=True', '#find/documents?every=', '#find/documents?every=true&every=true', '#find/documents?state=reflected',
  '#find/documents?document=f_abc', '#find/batches?state=open', '#find/batches?state=Reflected', '#find/batches?state=status_done', '#find/batches?document=a/b', '#find/batches?document=ab',
  '#find/batches?batch=b_one', '#find/batches?blocking=true', '#find/questions?blocking=yes', '#find/questions?blocking=1', '#find/questions?batch=ab', '#find/questions?batch=b.one',
  '#find/questions?node=n_abc', '#find/questions?state=reflected', '#find/changes?every=true&node=n_abc', '#find/changes?every=false', '#find/changes?node=n a', '#find/changes?node=ab',
  '#find/changes?document=f_abc', '#find/changes?batch=b_one', '#find/changes?offset=25', '#find/questions?limit=50'];

test('an address of these lists with a value, an argument or a pair the contract does not have names no list and asks nothing', async (t) => {
  const page = await list(t, REFUSED[0]);
  for (const hash of REFUSED) {
    assert.equal(parseFindAddress(hash), null, hash);
    await page.open(hash);
    assert.equal(page.title().textContent, L.none, hash);
    assert.equal(page.rows().length, 0);
  }
  assert.deepEqual(page.srv.asked, [], 'no request was made');
  // An ID is held to the pattern the server holds it to (a batch and a Node by the ID pattern, a document by the document pattern).
  for (const id of ['ab', 'abc', 'b_one', 'f_3b1c9d0e7a2f4c55.2', 'a'.repeat(80), 'a'.repeat(81), 'b one', 'b/one', '..', '...', 'n_규칙', '']) {
    for (const [hash, params] of [[`#find/questions?batch=${id}`, { kind: 'questions', batch: id }], [`#find/batches?document=${id}`, { kind: 'batches', document: id }],
      [`#find/changes?node=${id}`, { kind: 'changes', node: id }]]) {
      assert.equal(parseFindAddress(hash) !== null, requestFaults('/api/find', { ...params, limit: PAGE }).length === 0, hash);
    }
  }
  page.done();
});

// --- each list, each argument -------------------------------------------------------------------------
// What the stand-in's lists hold for each narrowing (ledger-standin.mjs): the request, the name, the unit, the total.
const CASES = [
  ['#find/documents', { kind: 'documents' }, 'documents.open', 'documents', launcher(HOME, 'documents').number],
  ['#find/documents?every=true', { kind: 'documents', every: 'true' }, 'documents.every', 'documents', launcher(HOME, 'documents').of],
  ['#find/batches', { kind: 'batches' }, 'batches.all', 'batches', 54],
  ['#find/batches?state=reflected', { kind: 'batches', state: 'reflected' }, 'batches.state', 'batches', 49],
  ['#find/batches?state=withdrawn', { kind: 'batches', state: 'withdrawn' }, 'batches.state', 'batches', 1],
  [`#find/batches?document=${DOC}`, { kind: 'batches', document: DOC }, 'batches.document', 'batches', 4],
  [`#find/batches?state=reflected&document=${DOC}`, { kind: 'batches', state: 'reflected', document: DOC }, 'batches.state.document', 'batches', 3],
  ['#find/questions', { kind: 'questions' }, 'questions.all', 'questions', 7],
  ['#find/questions?blocking=true', { kind: 'questions', blocking: 'true' }, 'questions.blocking', 'questions', 2],
  ['#find/questions?blocking=false', { kind: 'questions', blocking: 'false' }, 'questions.nonblocking', 'questions', 5],
  ['#find/questions?batch=b_one', { kind: 'questions', batch: 'b_one' }, 'questions.batch', 'questions', 2],
  [`#find/questions?document=${DOC}`, { kind: 'questions', document: DOC }, 'questions.document', 'questions', 4],
  [`#find/questions?blocking=true&batch=b_one&document=${DOC}`, { kind: 'questions', blocking: 'true', batch: 'b_one', document: DOC }, 'questions.blocking.batch.document', 'questions', 1],
  ['#find/changes', { kind: 'changes' }, 'changes.records', 'changesets', launcher(HOME, 'changes').number],
  ['#find/changes?every=true', { kind: 'changes', every: 'true' }, 'changes.every', 'entries', launcher(HOME, 'changes').number + 2],
  [`#find/changes?node=${NODE}`, { kind: 'changes', node: NODE }, 'changes.node', 'entries', 3],
];

test('each list with each argument: the request it makes, its name, how many in its own unit, at most 50 rows, and the command that prints the number or the words that none does', async (t) => {
  const page = await list(t, CASES[0][0]);
  for (const [hash, params, title, unit, count] of CASES) {
    await page.open(hash);
    assert.deepEqual(page.srv.last().params, { ...params, limit: PAGE }, hash);
    assert.equal(page.title().textContent, L.title[title], `${hash}: the server's name in words`);
    assert.equal(total(page), L.total[unit](count), hash);
    assert.equal(page.rows().length, Math.min(count, PAGE), hash);
    const answer = page.find.page;
    assert.equal(answer.head.title, title);
    if (answer.head.cli) {
      assert.equal(cli(page).querySelector('.cli').getAttribute('title'), `${S.cliTitle}\n${answer.head.cli}`, `${hash}: the server's command, whole`);
      assert.equal(cli(page).querySelector('.note').textContent, L.field(answer.head.field));
    } else assert.equal(cli(page).textContent, L.noCommand, `${hash}: no command prints this number`);
  }
  // The commands are the server's: every list of the ledger and the questions without a narrowing has one, the documents with an open section none.
  await page.open('#find/questions?blocking=true');
  assert.match(cli(page).querySelector('.cli').getAttribute('title'), /bulk map/);
  assert.equal(cli(page).querySelector('.note').textContent, L.field('counts.questions.blocking'));
  await page.open('#find/questions?batch=b_one');
  assert.equal(cli(page).querySelector('.note').textContent, L.field('batches[batchId=b_one].questions'));
  page.done();
});

test('the rows say what each is in words and symbols, and why it is in its list; the questions are "recorded", never "open"', async (t) => {
  const page = await list(t, '#find/documents');
  // A document: its path, classification and split, its sections by state (a symbol and a word each), its Nodes,
  // input batches and recorded questions, the registered file at its path, and why it is here.
  const first = sample('documents', 'the open documents').result.rows[0];
  const row = page.rows()[0];
  assert.equal(row.querySelector('[data-act=row]').textContent, first.path);
  const states = [...row.querySelectorAll('.fl-states .fl-cnum')];
  assert.deepEqual(states.map((el) => el.childNodes[el.childNodes.length - 1].textContent), values.sectionStates.filter((state) => first.states[state] > 0).map((state) => `${O.sectionState[state]} ${first.states[state]}`),
    'each state with sections, in words and with its number, in the order of the states');
  assert.ok(states.every((el) => el.children[0].getAttribute('aria-hidden') === 'true' && el.children[0].textContent.trim()), 'and a symbol, which a screen reader skips');
  assert.equal(new Set(states.map((el) => el.children[0].textContent)).size, states.length, 'one symbol per state: no colour tells them apart');
  assert.ok(row.textContent.includes(S.find.list.doc.questions(first.questions, first.blocking)));
  assert.equal(whyOf(page), L.why.open(first.why.sections));
  assert.equal(page.at('file', '2', page.findRoot).textContent, S.find.list.doc.file, 'a document at the path of a registered file leads to its screen');
  await page.open('#find/documents?every=true');
  assert.equal(whyOf(page), L.why.indexed(first.open));
  assert.equal(whyOf(page, 20), L.why.indexed(0), 'every document, also one without an open section');
  // An input batch: its ID and state in words, its revision, Proposal and expected ChangeSet, its first document.
  await page.open('#find/batches');
  const batch = sample('batches', 'every batch').result.rows[0];
  assert.equal(page.rows()[0].querySelector('[data-act=row]').textContent, `${batch.id}${O.batchState[batch.state]}`);
  assert.equal(whyOf(page), L.why.ledger);
  assert.equal(page.at('doc', '0', page.findRoot).textContent, batch.first.path);
  // The drawn words of every row: its sections in its documents, the first document and "+N" for the others
  // (none for one document), the Nodes it created and its questions with how many block.
  const batches = sample('batches', 'every batch').result.rows;
  assert.ok(batches.some((row) => row.documents > 1) && batches.some((row) => row.documents === 1) && batches.some((row) => row.blocking > 0) && batches.some((row) => row.sections !== row.documents),
    'the sample has a batch of several documents, one of one document, one with a blocking question and one with more sections than documents');
  batches.forEach((row, i) => { // the stand-in's first rows are the sample's
    const meta = page.rows()[i].querySelectorAll('.fl-meta').map((el) => el.textContent);
    assert.equal(meta[1], `${S.find.list.batch.sections(row.sections, row.documents)} · ${row.first.path}${row.documents > 1 ? ` ${S.focus.source.more(row.documents - 1)}` : ''}`, row.id);
    assert.equal(meta[2], S.find.list.batch.counts(row.nodes, row.questions, row.blocking, row.assumptions), row.id);
  });
  await page.open('#find/batches?state=reflected');
  assert.equal(whyOf(page), L.why.state);
  await page.open(`#find/batches?document=${DOC}`);
  assert.equal(whyOf(page), L.why.document(1));
  // A recorded question: blocking or not in words, its text, its batch and the batch's state.
  await page.open('#find/questions');
  const question = sample('questions', 'every question').result.rows[0];
  assert.equal(page.rows()[0].querySelector('[data-act=row]').textContent, `${O.blocking}${question.text}`);
  assert.equal(page.rows()[1].querySelector('.fl-block').textContent, O.notBlocking);
  // Its batch, its ID, its first document (no "+N" for one document) and its related Nodes, drawn as sent.
  const questions = sample('questions', 'every question').result.rows;
  assert.ok(questions.some((row) => row.nodes !== row.documents), 'the sample tells related Nodes from documents');
  questions.forEach((row, i) => {
    assert.equal(page.rows()[i].querySelector('.fl-meta').textContent, `${S.find.list.question.batch} ${row.batchId} (${O.batchState[row.batchState]}) · ${row.id}`
      + `${row.first ? ` · ${row.first.path}${row.documents > 1 ? ` ${S.focus.source.more(row.documents - 1)}` : ''}` : ''} · ${S.find.list.question.nodes(row.nodes)}`, row.id);
  });
  assert.equal(whyOf(page), L.why.recorded);
  for (const strings of [EN, KO]) {
    const F = strings.find.list;
    const words = [...Object.entries(F.title).filter(([key]) => key.startsWith('questions.')).map(([, value]) => value), F.total.questions(2), F.why.recorded,
      F.doc.questions(2, 1), F.batch.counts(1, 2, 1, 0), strings.docs.sourceMapSub].join('\n');
    assert.doesNotMatch(words, /\bopen\b|열린 질문/i, 'a question the ledger keeps is recorded: the ledger keeps no answer, so it is never called open');
  }
  // A history entry: its ID and reason, its status, its trigger, approval and request hash.
  await page.open('#find/changes');
  const record = sample('changes', 'the records').result.rows[0];
  const change = page.rows()[0];
  assert.equal(change.querySelector('[data-act=row]').textContent, `${record.id}${record.trigger.reason}`);
  assert.ok(change.textContent.includes(O.change.status[record.status]));
  assert.ok(change.textContent.includes(record.approval.approvedBy), 'the approver');
  assert.equal(change.querySelector(`code[title="${record.requestHash}"]`).getAttribute('title'), record.requestHash, 'the whole request hash is there');
  assert.equal(whyOf(page), L.change.record);
  const failed = page.rows()[sample('changes', 'the records').result.rows.findIndex((row) => row.requestHash === null)];
  assert.ok(failed.textContent.includes(O.change.noHash), 'an entry without a journal says so');
  await page.open('#find/changes?every=true');
  assert.equal(whyOf(page), L.why.entry(O.change.source.changeset));
  assert.equal(whyOf(page, launcher(HOME, 'changes').number), L.why.entry(O.change.source.journal));
  await page.open(`#find/changes?node=${NODE}`);
  const roles = sample('changes', 'the entries of a Node of two batches').result.rows[0].why.roles;
  assert.ok(whyOf(page).startsWith(L.why.roles('').trim()), 'the roles the entry names the Node in');
  assert.ok(roles.length > 0);
  page.done();
});

test('a list is about what it is narrowed to: the document and the input batch open their screens, a Node opens at its connections', async (t) => {
  const page = await list(t, `#find/batches?state=reflected&document=${DOC}`);
  const doc = sample('documents', 'the open documents').result.rows[0];
  assert.equal(subject(page).textContent, `${L.subject.document} ${doc.path}`, 'the path the answer gives');
  await page.press(page.at('subject', 'document', page.findRoot));
  assert.equal(page.nav.read(), `#focus/doc/${DOC}`);
  assert.ok(page.p1.sourcePaths().includes(`/api/focus/doc/${DOC}`), 'document Focus reads its document');
  await page.back();
  await page.open(`#find/questions?batch=b_one&document=${DOC}`);
  assert.equal(texts(page.act('subject', page.findRoot)).join(' · '), `b_one${O.batchState.reflected} · ${DOC}`,
    'the batch and its state, then the document by its ID: the answer names the batch, which comes first (contract 6.3)');
  await page.press(page.at('subject', 'batch', page.findRoot));
  assert.equal(page.nav.read(), '#focus/batch/b_one');
  await page.back();
  // The history of a Node: the Node in its head; pressed, it opens at Connections (the entry `changes`).
  await page.open(`#find/changes?node=${NODE}`);
  const named = sample('changes', 'the entries of a Node of two batches').result.head.subject;
  const target = page.p1.source.targetOf(NODE);
  assert.ok(subject(page).textContent.includes(target ? target.key : NODE));
  if (!target) assert.ok(subject(page).textContent.includes(L.subject.notInModel), 'a Node not in the model now is named by its ID and said to be gone');
  assert.equal(named.kind, 'node');
  page.done();
});

test('the history of a Node of the model names it in its head, and the Node opens at Connections', async (t) => {
  const page = mount(t, { hash: '#focus' });
  await page.read();
  const id = [...page.p1.nodes.keys()][0];
  const target = page.p1.source.targetOf(id);
  page.p1.source.histories.set(id, 4);
  await page.open(`#find/changes?node=${id}`);
  assert.equal(total(page), L.total.entries(4), 'as many entries as the card\'s history line counts');
  const button = page.act('subject', page.findRoot)[0];
  assert.ok(button.textContent.includes(target.key) && button.textContent.includes(target.title));
  await page.press(button);
  assert.deepEqual([page.calls.nodes.at(-1), page.calls.entries.at(-1)], [id, 'changes']);
  assert.equal(defaultLens('changes'), lensOf('changes'), 'the entry opens the lens source-contract.json names');
  assert.equal(lensOf('changes'), 'connections');
  page.done();
});

test('a row opens its screen: a document its document Focus, an input batch and a question their batch Focus, a ChangeSet its ChangeSet Focus; Back returns to the list', async (t) => {
  const FIRST_BATCH = sample('batches', 'every batch').result.rows[0];
  const page = await list(t, '#find/documents');
  const active = () => page.dom.document.activeElement;
  const cases = [['#find/documents', 'row', '0', `#focus/doc/${DOC}`, `/api/focus/doc/${DOC}`],
    ['#find/documents', 'file', '2', '#focus/file/a_1fc0bd8989555e2aa8c74ca6fa2c6c9a', null],
    ['#find/batches', 'row', String(sample('batches', 'every batch').result.rows.findIndex((row) => row.id === 'b_one')), '#focus/batch/b_one', '/api/focus/batch/b_one'],
    ['#find/batches', 'doc', '0', `#focus/doc/${FIRST_BATCH.first.id}`, `/api/focus/doc/${FIRST_BATCH.first.id}`],
    ['#find/questions', 'row', '0', '#focus/batch/b_one', '/api/focus/batch/b_one'],
    ['#find/questions', 'doc', '0', `#focus/doc/${DOC}`, `/api/focus/doc/${DOC}`],
    ['#find/changes', 'row', '0', `#focus/change/${sample('changes', 'the records').result.rows[0].id}`, null]];
  for (const [hash, act, at, opened, read] of cases) {
    await page.open(hash);
    const control = page.at(act, at, page.findRoot);
    await page.press(control);
    assert.equal(page.nav.read(), opened, `${hash} ${act} ${at}`);
    assert.equal(page.calls.addresses.at(-1), opened, 'a new entry of the history');
    assert.equal(page.calls.center, 'focus', 'the Connections screen shows it');
    if (read) assert.ok(page.p1.sourcePaths().includes(read), `${opened} is read`);
    await page.back();
    flushFocus();
    assert.equal(page.nav.read(), hash);
    same(active(), page.title(), `${hash}: Back returns the keyboard to the heading of the list`);
  }
  // A ChangeSet the list names: its screen is the history's (the record of the samples), with no ledger needed.
  page.done();
});

// --- paging, no ledger, gone --------------------------------------------------------------------------
test('every document is turned a page at a time: 50 rows a page, the address of each page, and the last page has the rest', async (t) => {
  const every = launcher(HOME, 'documents').of;
  assert.ok(every > 2 * PAGE, 'three pages');
  const page = await list(t, '#find/documents?every=true');
  assert.equal(page.rows().length, PAGE);
  await page.press(page.act('next', page.findRoot)[0]);
  assert.deepEqual(page.srv.last().params, { kind: 'documents', every: 'true', offset: PAGE, limit: PAGE });
  assert.equal(page.nav.read(), `#find/documents?every=true&offset=${PAGE}`);
  await page.press(page.act('next', page.findRoot)[0]);
  assert.equal(page.rows().length, every - 2 * PAGE);
  assert.equal(page.act('next', page.findRoot)[0].getAttribute('aria-disabled'), 'true');
  assert.equal(page.rows()[0].querySelector('[data-act=row]').textContent, `docs/part-${String(2 * PAGE).padStart(3, '0')}.md`);
  // The address read again (a reload): the same page.
  await page.open(`#find/documents?every=true&offset=${PAGE}`);
  assert.equal(page.rows()[0].querySelector('[data-act=row]').textContent, `docs/part-${String(PAGE).padStart(3, '0')}.md`);
  page.done();
});

// source-contract.json has a sample of a ledger that cannot be read for the documents only: the other two
// lists draw the same head (FindScreen.unavailable) and are held to it without a ledger.
for (const [home, state, hashes] of [[EMPTY, 'no_ledger', ['#find/documents', '#find/documents?every=true', '#find/batches', '#find/questions?blocking=true', `#find/questions?document=${DOC}`]],
  [L6_ONLY, 'ledger_unreadable', ['#find/documents', '#find/documents?every=true']]]) {
  test(`without a readable ledger (${state}) the lists of the ledger say why in the server's words and give no number, never 0; the ChangeSets need no ledger`, async (t) => {
    const page = await list(t, '#find/documents', { home });
    for (const hash of hashes) {
      await page.open(hash);
      const answer = page.find.page;
      assert.equal(answer.total, null);
      assert.equal(answer.head.unavailable.state, state);
      const box = page.findRoot.querySelector('.fl-unavailable');
      assert.equal(box.getAttribute('role'), 'note');
      assert.equal(page.findRoot.querySelector('.fl-total'), null, `${hash}: no total`);
      assert.doesNotMatch(page.findRoot.textContent, /\b0\b/, `${hash}: no 0 is written`);
      assert.equal(page.rows().length, 0);
      if (state === 'no_ledger') {
        assert.equal(box.querySelector('b').textContent, L.noLedger);
        assert.equal(box.querySelector('.cli').getAttribute('title'), `${S.cliTitle}\n${answer.head.unavailable.cli}`, 'the line that starts the server with a ledger, the server\'s own');
      } else {
        assert.equal(box.querySelector('b').textContent, L.unreadable);
        assert.ok(box.textContent.includes(answer.head.unavailable.error.message), 'why it cannot be read');
      }
      assert.equal(page.live(), L.openedNoLedger(L.title[answer.head.title]));
    }
    await page.open('#find/changes');
    assert.equal(total(page), L.total.changesets(launcher(home, 'changes').number), 'the ChangeSet records are counted without a ledger');
    page.done();
  });
}

test('a list narrowed to an input batch or a document the ledger does not have says it is not in the ledger', async (t) => {
  const page = await list(t, '#find/questions?batch=b_nothing');
  assert.equal(page.findRoot.querySelector('.fl-lead').textContent, L.goneLedger);
  assert.equal(page.findRoot.querySelector('.fl-start.gone .note code').textContent, 'NOT_FOUND');
  await page.open('#find/batches?document=f_nothing');
  assert.equal(page.findRoot.querySelector('.fl-lead').textContent, L.goneLedger);
  assert.deepEqual(page.calls.failures, [], 'the page is told of no failure: the list says what is missing');
  page.done();
});

// --- late answers, snapshot, keyboard -----------------------------------------------------------------
test('a late answer of these lists never acts, and an answer of another snapshot lights "model changed"', async (t) => {
  const page = await list(t, '#find/changes');
  page.srv.hold();
  await page.open('#find/documents');
  await page.open('#find/questions');
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(0); // the documents arrive, late
  assert.equal(page.title().textContent, L.title['questions.all']);
  assert.equal(page.rows().length, 0);
  await page.srv.release(0);
  assert.equal(total(page), L.total.questions(7));
  // A choice, and Back before it has answered.
  await page.press(page.at('choice', 'true', page.findRoot));
  await page.back();
  await page.srv.release(1);
  await page.srv.release(0);
  assert.equal(total(page), L.total.questions(7), 'the late answer of the choice is dropped');
  assert.equal(page.nav.read(), '#find/questions');
  await page.srv.free();
  assert.equal(page.changed.hidden, true);
  page.srv.home.gui.snapshotHash = 'c'.repeat(64);
  await page.open('#find/batches');
  assert.equal(page.changed.hidden, false, 'a list of another snapshot lights "model changed" at once');
  page.done();
});

test('the keyboard: a list opened by an address or a choice has it on its heading, the rows are buttons in order, and a page keeps it on the heading', async (t) => {
  const page = await list(t, '#find/questions');
  const active = () => page.dom.document.activeElement;
  await page.press(page.at('choice', 'false', page.findRoot));
  flushFocus();
  same(active(), page.title(), 'a choice: the heading of its list');
  assert.deepEqual(page.rows().map((row) => row.querySelector('[data-act=row]').dataset.at), page.rows().map((_, at) => String(at)), 'one row control each, in order');
  await page.open('#find/documents?every=true');
  await page.press(page.act('next', page.findRoot)[1]);
  flushFocus();
  same(active(), page.title(), 'a page: the heading');
  page.done();
});
