// The screens of the ledger on the Connections tab (stage P4, focus.mjs): document Focus (#focus/doc/<id>),
// input batch Focus (#focus/batch/<id>) and ChangeSet Focus (#focus/change/<id>), with the way between a
// document and its registered file. The server is the stand-in of source-contract.json (source-standin.mjs),
// which answers each id as the sample that names it and faults any request, argument or field that file does
// not name; the Nodes and files are those of focus-contract.json and lens-contract.json.
import assert from 'node:assert/strict';
import test from 'node:test';

import { findAddress } from '../find.mjs';
import { PAGE, ROWS, SECTION_MARK, SECTION_STATES, approvalWords, fileAddress, focusAddress, ledgerCutWords, otherAddress } from '../focus.mjs';
import { S } from '../i18n.mjs';
import { S as KO } from '../strings.ko.mjs';
import { settled } from './fake-dom.mjs';
import { WHOLE, entryOf, model, mount } from './focus-standin.mjs';
import * as home from './home-standin.mjs';
import { sample as lensSample } from './lens-contract.mjs';
import { CONTRACT, sample } from './source-contract.mjs';

const { values } = CONTRACT;
const O = S.focus.other;
const D = O.doc;
const B = O.batch;
const C = O.change;
const G = S.focus.group;
const EVERY = sample('doc', 'a document in every state').result; // DESIGN.md
const CODE = sample('doc', 'a registered code file').result; // src/cart.ts
const ONE = sample('batch', 'a batch reflected').result; // b_one
const OF_BATCH = sample('change', 'a ChangeSet of a batch').result; // chg_0767…
const REVERT = sample('change', 'a revert').result;
const REVERTED = sample('change', 'a reverted ChangeSet').result;
const texts = (els) => els.map((el) => el.textContent);
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
const group = (page, key) => page.root.querySelector(`.fx-fgroup[data-key="${key}"]`);
const at = (page, act, where) => page.act(act).find((el) => el.dataset.at === where);
const fact = (page, name) => {
  const at = page.all('.fx-cfacts dt').findIndex((el) => el.textContent === name);
  return at < 0 ? null : page.all('.fx-cfacts dd')[at].textContent;
};
// The stand-in answers `route`/`id` with `answer` (made from the model's snapshot).
const put = (page, route, id, answer) => {
  answer.gui.snapshotHash = WHOLE.gui.snapshotHash;
  page.srv.source.answers.set(`${route}/${id}`, answer);
  return answer.result;
};
// The model of the Connections stand-in, with the Nodes the samples of the ledger name.
function withLedgerNodes() {
  const nodes = model();
  for (const row of [...ONE.nodes.rows, ...EVERY.nodes.layers.flatMap((layer) => layer.rows)]) {
    if (!nodes.has(row.id)) nodes.set(row.id, entryOf({ target: { id: row.id, key: row.key, title: row.title, layer: row.layer, type: row.type, lifecycle: row.lifecycle } }));
  }
  return nodes;
}
const overCap = (page) => {
  assert.ok(page.srv.faults.length > 0, 'the answer is over a cap of the contract');
  assert.deepEqual(page.srv.faults.filter((fault) => /^(the page read|a listener threw)/.test(fault)), []);
};

// --- document Focus -----------------------------------------------------------------------------------------

test('document Focus: the path, its kind and split, the ledger revision, its sections by state in symbol and word, the open ones, its Nodes by layer, batches and questions', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  await page.open(otherAddress('doc', EVERY.target.id));
  assert.deepEqual(page.srv.paths(), [], 'no Node, no ladder');
  assert.deepEqual(page.srv.sourcePaths(), [`/api/focus/doc/${EVERY.target.id}`]);
  const title = page.title();
  assert.equal(title.localName, 'h3');
  assert.equal(title.textContent, 'DESIGN.md');
  assert.deepEqual(texts(page.all('.fx-doc > .meta > *')), [O.kind.doc, 'design', D.split.headings, EVERY.target.id]);
  assert.equal(page.root.querySelector('.fx-ledger').textContent, O.ledger(EVERY.ledger.revision, '/work/app/work/ledger.json'), 'the ledger revision is named (D5)');
  assert.equal(page.root.querySelector('.fx-dfile').textContent, D.noFile);
  assert.equal(page.root.querySelector('.fl-cli .cli').getAttribute('title').split('\n')[1], EVERY.cli, 'the command to copy, whole');
  assert.equal(page.live(), D.opened('DESIGN.md', 9));
  // Each state: its symbol and word stand beside its number; a number above 0 opens its sections.
  assert.equal(page.root.querySelector('#fx-dstates-head').textContent, D.states(9));
  assert.deepEqual(texts(page.all('.fx-scount')), SECTION_STATES.map((state) => `${SECTION_MARK[state]} ${O.sectionState[state]} ${EVERY.states[state]}`));
  assert.deepEqual(page.act('fmore').filter((el) => SECTION_STATES.includes(el.dataset.at)).map((el) => el.getAttribute('aria-label')),
    SECTION_STATES.map((state) => D.stateTitle(O.sectionState[state], EVERY.states[state])));
  // The open sections: 4, each with its state in words and the Nodes made from it as text.
  const open = group(page, 'open');
  assert.equal(open.querySelector('h4').textContent, `${D.open} 4`);
  assert.deepEqual(texts(open.querySelectorAll('.fx-sec')), EVERY.open.rows.map((row) => `${SECTION_MARK[row.state]}${O.sectionState[row.state]}${row.heading}${O.nodesOf(row.nodes)}`));
  assert.equal(open.querySelectorAll('button').length, 0, 'every open section is here, and a section has no screen');
  // Nodes by layer: exact solid, approximate dashed, said in words too.
  assert.equal(page.root.querySelector('#fx-dnodes-head').textContent, D.nodes(2, 1, 1));
  assert.deepEqual(['L0', 'L2'].map((layer) => group(page, layer).querySelector('.fx-line').className), ['fx-line dashed', 'fx-line solid']);
  assert.ok(group(page, 'L0').textContent.includes(O.line.dashed) && group(page, 'L2').textContent.includes(O.line.solid));
  assert.deepEqual(texts(page.act('orow').map((el) => el.querySelector('.fx-cite'))), [O.approximate, O.exact]);
  // Its batches, newest first as the answer has them, and its questions with their batches as links.
  assert.deepEqual(texts(page.act('obatch').map((el) => el.querySelector('.key'))), ['b_three', 'b_two', 'b_one']);
  assert.deepEqual(texts(page.act('obatch').map((el) => el.querySelector('.fx-title'))), [O.batchState.not_applied, O.batchState.reflected, O.batchState.reflected]);
  assert.equal(group(page, 'questions').querySelector('.fx-gtypes').textContent, O.blockingCount(1));
  assert.deepEqual(texts(page.act('qbatch')), ['b_one', 'b_one', 'b_two']);
  // The outline: the screen's heading, its parts, the groups inside a part.
  assert.deepEqual([page.title(), page.root.querySelector('#fx-dstates-head'), group(page, 'open').querySelector('[data-act=fname]'), page.root.querySelector('#fx-dnodes-head'),
    group(page, 'L0').querySelector('[data-act=fname]'), group(page, 'batches').querySelector('[data-act=fname]')].map((el) => el.localName), ['h3', 'h4', 'h4', 'h4', 'h5', 'h4']);
  assert.equal(page.calls.targets.length, 0, 'an address names no Node for the details');
  page.done();
});

test('a number of a state opens its sections at the group route, under the numbers, and folds again; a Node of the document opens with its Source lens', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  await page.open(otherAddress('doc', EVERY.target.id));
  const pending = at(page, 'fmore', 'pending');
  assert.equal(pending.getAttribute('aria-expanded'), 'false');
  await page.press(pending);
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/doc/${EVERY.target.id}/group?group=pending&offset=0&limit=${PAGE}`);
  const box = group(page, 'pending');
  assert.ok(page.root.querySelector('.fx-dstates').contains(box), 'under the numbers');
  assert.equal(box.querySelector('h5').textContent, `${D.inState(O.sectionState.pending)} 2`);
  assert.deepEqual(texts(box.querySelectorAll('.fx-sec .fx-title')), EVERY.open.rows.filter((row) => row.state === 'pending').map((row) => row.heading));
  assert.equal(box.querySelector('.fx-pager .sub').textContent, G.range(1, 2, 2));
  assert.equal(at(page, 'fmore', 'pending').getAttribute('aria-expanded'), 'true');
  same(page.dom.document.activeElement, box.querySelector('[data-act=frows]'));
  await page.press(at(page, 'fmore', 'pending'));
  assert.equal(group(page, 'pending'), null);
  same(page.dom.document.activeElement, at(page, 'fmore', 'pending'), 'the keyboard stays on the number');
  // Another number while one is open: the first folds.
  await page.press(at(page, 'fmore', 'batched'));
  await page.press(at(page, 'fmore', 'deferred'));
  assert.deepEqual(page.all('.fx-dstates .fx-fgroup').map((el) => el.dataset.key), ['deferred']);
  // PRD-004, cited exactly: the Node at its Source lens, as a new path, the details at its Source tab.
  const [, cited] = page.act('orow');
  await page.press(cited);
  const id = EVERY.nodes.layers[1].rows[0].id;
  assert.equal(page.nav.read(), focusAddress(id, 'source'));
  assert.equal(page.calls.lenses.at(-1).entry, 'doc');
  assert.deepEqual(page.calls.details.at(-1), [id, { tab: 'source' }]);
  assert.equal(page.title().textContent, 'A cited Node that pays');
  await page.back();
  assert.equal(page.title().textContent, 'DESIGN.md');
  // A batch of the document, and the batch of a question: input batch Focus.
  await page.press(page.act('obatch')[1]);
  assert.equal(page.nav.read(), otherAddress('batch', 'b_two'));
  await page.back();
  await page.press(page.act('qbatch')[0]);
  assert.equal(page.nav.read(), otherAddress('batch', 'b_one'));
  page.done();
});

test('a document with a registered file links to the file\'s screen, and the file\'s screen links back; a file at no document\'s path says so', async (t) => {
  const page = mount(t);
  const doc = put(page, 'doc', CODE.target.id, sample('doc', 'a registered code file'));
  const file = lensSample('file', 'a file with units, Nodes of two layers and two rules').result.target; // a_cart_api
  doc.file = { id: file.id, path: file.path };
  await page.open(otherAddress('doc', CODE.target.id));
  assert.deepEqual(texts(page.all('.fx-doc > .meta > *')), [O.kind.doc, 'design', D.split.whole, CODE.target.id]);
  assert.deepEqual(page.act('fmore').filter((el) => SECTION_STATES.includes(el.dataset.at)).map((el) => el.dataset.at), ['batched'], 'a state of no section is text: 0');
  assert.deepEqual(texts(page.all('.fx-lzero')), ['0', '0', '0', '0', '0']);
  assert.equal(page.root.querySelector('.fx-dfile').textContent, `${D.file} ${file.path}`);
  assert.deepEqual(texts(page.all('.fx-sec .fx-title')), [O.wholeFile], 'a file kept whole is one section, said in words');
  assert.deepEqual(page.all('.fx-sec .fx-title').map((el) => el.getAttribute('title')), [O.wholeFile], 'and its words are whole in the title (browser-use-2)');
  assert.equal(page.root.querySelector('section[aria-labelledby=fx-dnodes-head] > .note').textContent, D.noNodes);
  assert.equal(group(page, 'questions').querySelector('.note').textContent, D.noQuestions);
  await page.press(page.act('ofile')[0]);
  assert.equal(page.nav.read(), fileAddress(file.id));
  assert.equal(page.title().textContent, file.path);
  // The way back is asked after the file's own answer; the stand-in has no document at that path.
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/file/${file.id}/doc`);
  assert.equal(page.root.querySelector('.fx-fdoc').textContent, S.focus.file.noDoc);
  // With one: its link, which opens document Focus.
  put(page, 'fileDoc', file.id, { result: { id: file.id, document: { id: CODE.target.id, path: CODE.target.path, classification: 'design' } },
    gui: sample('fileDoc', 'a registered file at a document path').gui });
  await page.back();
  await page.back(1);
  assert.equal(page.root.querySelector('.fx-fdoc').textContent, `${S.focus.file.doc} ${CODE.target.path}`);
  await page.press(page.act('fdoc')[0]);
  assert.equal(page.nav.read(), otherAddress('doc', CODE.target.id));
  assert.deepEqual(page.srv.faults, [], 'the file with no document is checked as the sample with one (source-standin.mjs)');
});

test('the file\'s way back: nothing on a server without a ledger, the message of a ledger that cannot be read, one line with [Try again] when it fails; the file stays', async (t) => {
  let page = mount(t);
  page.srv.source.ledger = 'none';
  await page.open(fileAddress('a_cart_api'));
  assert.equal(page.root.querySelector('.fx-fdoc'), null);
  assert.ok(page.all('.fx-fgroup').length > 0);
  page.done();
  // No sample of the way back has a ledger that cannot be read (contract 4.5 says it answers as the others do):
  // the answer of document Focus stands for it, and the stand-in names the two fields no sample of it shows.
  page = mount(t);
  const unreadable = sample('doc', 'a ledger that cannot be read');
  put(page, 'fileDoc', 'a_cart_api', unreadable);
  await page.open(fileAddress('a_cart_api'));
  assert.equal(page.root.querySelector('.fx-fdoc').textContent, S.focus.file.docUnreadable(unreadable.gui.unavailable.error.message));
  assert.deepEqual(page.srv.faults, ['gui.unavailable.cli is null; the samples have string', 'gui.unavailable.error is object; the samples have null']);
  page = mount(t);
  page.srv.errors.set('a_cart_api/fileDoc', { code: 'INTERNAL', message: 'down', status: 500 });
  await page.open(fileAddress('a_cart_api'));
  const failed = page.root.querySelector('.fx-fdoc');
  assert.equal(failed.getAttribute('role'), 'alert');
  assert.ok(failed.textContent.startsWith(S.focus.file.docFailed));
  assert.deepEqual(page.calls.failures, ['INTERNAL']);
  page.srv.errors.delete('a_cart_api/fileDoc');
  await page.press(page.act('fdocretry')[0]);
  assert.equal(page.root.querySelector('.fx-fdoc').textContent, S.focus.file.noDoc);
  page.done();
});

test('a cut document Focus as the server gives it: the long path whole in its title, 6 rows a group with the way to the rest, the cut in words', async (t) => {
  const page = mount(t);
  const long = sample('doc', 'a ledger at the limits: a document of long names').result;
  await page.open(otherAddress('doc', long.target.id));
  assert.equal(page.title().getAttribute('title'), long.target.path);
  assert.equal(page.root.querySelector('.fx-doc > .fx-cut').textContent, ledgerCutWords(long.cut).join(' '));
  // The Nodes made from it, exact and approximate each in its place (a sample where they differ), in the head and each layer.
  assert.notEqual(long.nodes.exact, long.nodes.approximate);
  assert.equal(page.root.querySelector('#fx-dnodes-head').textContent, D.nodes(long.nodes.total, long.nodes.exact, long.nodes.approximate));
  for (const layer of long.nodes.layers) {
    assert.notEqual(layer.exact, layer.approximate);
    assert.equal(group(page, layer.layer).querySelector('.fx-gtypes').textContent, D.layerCounts(layer.total, layer.exact, layer.approximate));
    assert.equal(group(page, layer.layer).querySelectorAll('[data-act=orow]').length, ROWS);
    assert.equal(at(page, 'fmore', layer.layer).textContent, G.more(layer.total - ROWS));
  }
  assert.equal(at(page, 'fmore', 'questions').textContent, G.more(long.questions.total - ROWS));
  assert.deepEqual(page.srv.faults, []);
  page.done();
});

// --- input batch Focus --------------------------------------------------------------------------------------

test('input batch Focus: its state, the ledger revision it was made in, its Proposal and the ChangeSet expected, its sections by document, the Nodes it created, questions and assumptions', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  await page.open(otherAddress('batch', 'b_one'));
  assert.equal(page.title().textContent, 'b_one');
  assert.deepEqual(texts(page.all('.fx-batch > .meta > *')), [O.kind.batch, O.batchState.reflected]);
  assert.equal(page.root.querySelector('.fx-bmeta').textContent, `${B.revision(2)} · ${B.proposal} prop_one`);
  assert.equal(page.root.querySelector('.fx-ledger').textContent, O.ledger(ONE.ledger.revision, '/work/app/work/ledger.json'));
  assert.equal(page.root.querySelector('.fx-bchange').textContent, `${B.expected} ${ONE.change.id} · ${O.execution.committed}`);
  assert.equal(page.live(), B.opened('b_one', 2));
  assert.equal(page.root.querySelector('#fx-bsec-head').textContent, B.sections(2, 1));
  // The command beside the sections names the batch's own row, whose field is this number (not every batch's list).
  const command = page.root.querySelector('section[aria-labelledby=fx-bsec-head] > .fl-cli');
  assert.equal(ONE.field, 'batches[batchId=b_one].sections');
  assert.equal(command.querySelector('.note').textContent, S.find.list.field(ONE.field));
  assert.equal(command.querySelector('.cli').getAttribute('title').split('\n')[1], ONE.cli);
  const key = `sections/${ONE.sections.groups[0].document.id}`;
  assert.equal(group(page, key).querySelector('h5').textContent, 'DESIGN.md 2');
  assert.deepEqual(texts(group(page, key).querySelectorAll('.fx-sec .fx-title')), ['설계 / 담기', '설계 / 빼기']);
  assert.deepEqual(group(page, key).querySelectorAll('.fx-sec .fx-title').map((el) => el.getAttribute('title')), ['설계 / 담기', '설계 / 빼기'], 'a heading cut to its cell is whole in its title (browser-use-2)');
  assert.equal(group(page, 'sections'), null, 'every document is drawn: no list of every section');
  assert.equal(page.root.querySelector('section[aria-labelledby=fx-bnodes-head] > .note').textContent, B.nodeCounts(2, 2, 0));
  assert.deepEqual(texts(page.act('orow').map((el) => el.querySelector('.key'))), ['FND-001', 'PRD-004']);
  assert.equal(page.act('qbatch').length, 0, 'a question of the batch on screen does not link to it');
  assert.deepEqual(texts(page.all('.fx-q .fx-qb')), [O.blocking, O.notBlocking]);
  assert.equal(group(page, 'assumptions').querySelector('.note').textContent, B.noAssumptions);
  // Its links: the ChangeSet, the document of a group, and a Node it created (at its Source lens).
  await page.press(page.act('bchange')[0]);
  assert.equal(page.nav.read(), otherAddress('change', ONE.change.id));
  await page.back();
  await page.press(at(page, 'odoc', key));
  assert.equal(page.nav.read(), otherAddress('doc', ONE.sections.groups[0].document.id));
  await page.back();
  await page.press(page.act('orow')[0]);
  assert.equal(page.nav.read(), focusAddress(ONE.nodes.rows[0].id, 'source'));
  assert.equal(page.calls.lenses.at(-1).entry, 'batch');
  assert.deepEqual(page.calls.details.at(-1), [ONE.nodes.rows[0].id, { tab: 'source' }]);
  page.done();
});

test('input batch Focus in each state of its ChangeSet: not applied, no Proposal, withdrawn with a retired Proposal', async (t) => {
  let page = mount(t);
  await page.open(otherAddress('batch', 'b_three'));
  const three = sample('batch', 'a batch not applied').result;
  assert.equal(page.root.querySelector('.fx-bchange').textContent, `${B.expected} ${three.change.id} · ${B.notApplied}`);
  assert.equal(page.act('bchange').length, 0, 'a ChangeSet the history does not have is no link');
  assert.equal(group(page, 'nodes').querySelector('.note').textContent, B.noNodes);
  page.done();
  page = mount(t);
  await page.open(otherAddress('batch', 'b_four'));
  assert.equal(page.root.querySelector('.fx-bmeta').textContent, `${B.revision(6)} · ${B.noProposal}`);
  assert.equal(page.root.querySelector('.fx-bchange').textContent, B.noChange);
  assert.equal(page.all('.fx-batch > .meta > *')[1].textContent, O.batchState.unlinked);
  page.done();
  page = mount(t);
  await page.open(otherAddress('batch', 'b_five'));
  assert.deepEqual(texts(page.all('.fx-batch > .meta > *')), [O.kind.batch, O.batchState.withdrawn], 'withdrawn is said once (browser-truth-9)');
  const retired = page.root.querySelector('.fx-bretired');
  assert.equal(retired.querySelector('h4').textContent, `${B.retired} 1`);
  assert.equal(retired.querySelector('li').textContent, `prop_gone · ${B.expected} chg_d562e1d493945f899780ced629dc3a31 · ${B.notApplied}`);
  page.done();
});

test('input batch Focus at the limits: 12 document groups and the list of every section, 6 Nodes and the way to every one, 6 questions, the cut said in words', async (t) => {
  const page = mount(t);
  const big = sample('batch', 'a ledger at the limits: a batch of 500 sections').result;
  await page.open(otherAddress('batch', big.target.id));
  const groups = page.all('.fx-fgroup').filter((el) => el.dataset.key.startsWith('sections/'));
  assert.equal(groups.length, values.batchGroupsMax);
  const every = group(page, 'sections');
  assert.ok(every.textContent.includes(O.leftOut(167 - values.batchGroupsMax)));
  assert.equal(at(page, 'fmore', 'sections').textContent, G.more(500));
  assert.equal(group(page, 'nodes').querySelectorAll('[data-act=orow]').length, ROWS);
  assert.equal(group(page, 'nodes').querySelector('h5').textContent, `${B.created} ${big.nodes.total}`);
  assert.equal(at(page, 'fmore', 'nodes').textContent, G.more(big.nodes.total - ROWS), 'the way on names the rows of the route: nodes.total less those shown');
  assert.equal(group(page, 'questions').querySelectorAll('.fx-q').length, ROWS);
  assert.equal(at(page, 'fmore', 'questions').textContent, G.more(300 - ROWS));
  assert.equal(group(page, 'assumptions').querySelectorAll('.fx-text').length, 2);
  assert.equal(page.root.querySelector('.fx-batch > .fx-cut').textContent, ledgerCutWords(big.cut).join(' '));
  // Every section of the batch, at the group route: the rows name their document, which opens.
  await page.press(at(page, 'fmore', 'sections'));
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/batch/${big.target.id}/group?group=sections&offset=0&limit=${PAGE}`);
  const carried = big.sections.groups.reduce((sum, found) => sum + found.rows.length, 0); // the stand-in lists the rows of the groups the answer carries
  assert.equal(group(page, 'sections').querySelectorAll('.fx-sec').length, Math.min(PAGE, carried));
  assert.equal(group(page, 'sections').querySelector('.fx-pager .sub').textContent, G.range(1, Math.min(PAGE, carried), carried));
  assert.ok(page.act('odoc', group(page, 'sections')).length > 0);
  // A document group opens at the route narrowed to its document.
  const first = groups[0].dataset.key;
  await page.press(at(page, 'fclose', 'sections'));
  assert.equal(at(page, 'fmore', first).textContent, G.whole, 'a group of 3 sections shows them all, cut: the way to their whole texts');
  page.done();
});

test('input batch Focus holds its caps whatever the answer carries: 12 document groups, 6 rows a group, 6 retired Proposals', async (t) => {
  const page = mount(t);
  const big = put(page, 'batch', 'b_one', sample('batch', 'a batch reflected'));
  const [first] = big.sections.groups;
  big.sections = { total: 15 * 9, documents: 15, groups: Array.from({ length: 15 }, (_, i) => ({ ...first, document: { ...first.document, id: `f_${String(i).padStart(16, '0')}` }, total: 9,
    rows: Array.from({ length: 9 }, (__, r) => ({ ...first.rows[0], id: `sec_${i}_${r}` })) })) };
  big.retired = { total: 9, rows: Array.from({ length: 9 }, (_, i) => ({ proposalId: `prop_${i}`, changeSetId: null, executionStatus: null })) };
  big.nodes.rows = Array.from({ length: 9 }, (_, i) => ({ ...big.nodes.rows[0], id: `n_${i}`, key: `FND-${i}` }));
  big.nodes.created = 9;
  big.nodes.total = 9;
  await page.open(otherAddress('batch', 'b_one'));
  const groups = page.all('.fx-fgroup').filter((el) => el.dataset.key.startsWith('sections/'));
  assert.equal(groups.length, values.batchGroupsMax);
  for (const el of groups) assert.equal(el.querySelectorAll('.fx-sec').length, ROWS);
  assert.ok(group(page, 'sections').textContent.includes(O.leftOut(3)));
  assert.equal(page.all('.fx-bretired li').length, ROWS);
  assert.ok(page.root.querySelector('.fx-bretired').textContent.includes(O.moreRows(3)));
  assert.equal(page.all('.fx-bretired li')[0].textContent, `prop_0 · ${B.noChange}`);
  assert.equal(group(page, 'nodes').querySelectorAll('[data-act=orow]').length, ROWS);
  overCap(page);
});

test('input batch Focus: the number on its Nodes is those the model has now (the rows its route lists), and the created Nodes the model no longer has are said', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  const one = put(page, 'batch', 'b_one', sample('batch', 'a batch reflected'));
  one.nodes.created = 5; // three of the five it created were deleted, erased or merged away since
  await page.open(otherAddress('batch', 'b_one'));
  assert.equal(page.root.querySelector('section[aria-labelledby=fx-bnodes-head] > .note').textContent, `${B.nodeCounts(5, 2, 0)} ${B.notNow(3)}`);
  assert.equal(group(page, 'nodes').querySelector('h5').textContent, `${B.created} 2`, 'nodes.total, not created');
  assert.equal(at(page, 'fmore', 'nodes'), undefined, 'both Nodes the model has are drawn: no way on');
  assert.deepEqual(page.srv.faults, []);
  page.done();
});

test('input batch Focus when the history cannot be read: the ledger\'s part as always, the execution states unknown and why; the ChangeSet is named, not linked', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  const answer = put(page, 'batch', 'b_one', sample('batch', 'a history that cannot be read'));
  answer.retired = { total: 1, rows: [{ proposalId: 'prop_gone', changeSetId: 'chg_d562e1d493945f899780ced629dc3a31', executionStatus: null }] };
  await page.open(otherAddress('batch', 'b_one'));
  assert.equal(page.title().textContent, 'b_one');
  assert.equal(page.root.querySelector('.fx-bchange').textContent, `${B.expected} ${answer.change.id} · ${B.unknownState}`);
  assert.equal(page.act('bchange').length, 0);
  const why = page.root.querySelector('.fx-herror');
  assert.equal(why.textContent, B.historyError(answer.historyError.message));
  assert.equal(why.getAttribute('title'), answer.historyError.code);
  assert.equal(page.root.querySelector('.fx-bretired li').textContent, `prop_gone · ${B.expected} chg_d562e1d493945f899780ced629dc3a31 · ${B.unknownState}`);
  assert.equal(page.root.querySelector('#fx-bsec-head').textContent, B.sections(2, 1), 'the ledger\'s part is drawn as always');
  assert.equal(page.act('orow').length, 2);
  assert.deepEqual(page.srv.faults, []);
  page.done();
  // The history read again: no such words.
  const read = mount(t);
  await read.open(otherAddress('batch', 'b_one'));
  assert.equal(read.root.querySelector('.fx-herror'), null);
  assert.equal(read.root.querySelector('.fx-bchange').textContent, `${B.expected} ${ONE.change.id} · ${O.execution.committed}`);
  read.done();
});

// --- ChangeSet Focus ----------------------------------------------------------------------------------------

test('ChangeSet Focus: status, record and run in words, its times, trigger, approval, request hash, input batch, reverts, impacts and command', async (t) => {
  const page = mount(t, { nodes: withLedgerNodes() });
  await page.open(otherAddress('change', OF_BATCH.target.id));
  assert.equal(page.title().textContent, OF_BATCH.target.id);
  assert.deepEqual(texts(page.all('.fx-change > .meta > *')), [O.kind.change, C.status.applied, O.execution.committed, C.source.changeset]);
  assert.equal(page.all('.fx-ctimes').length, 1);
  assert.equal(fact(page, C.trigger), 'external prop_one — Fixture prop_one');
  assert.equal(fact(page, C.approval), approvalWords(OF_BATCH.approval, S, undefined, S.focus.approval.approvedFact));
  assert.equal(fact(page, C.requestHash), OF_BATCH.requestHash);
  assert.equal(fact(page, C.batch), `b_one (${O.batchState.reflected})`);
  assert.equal(fact(page, C.reverts), C.noReverts);
  assert.equal(fact(page, C.impacts), '0');
  assert.equal(page.root.querySelector('.fl-cli .cli').getAttribute('title').split('\n')[1], OF_BATCH.cli);
  assert.ok(page.root.querySelector('.fl-cli').textContent.endsWith(C.prints));
  assert.equal(page.live(), C.opened(OF_BATCH.target.id, 3));
  // Operations by entity and action: a Node opens itself at Connections with its history; a file its screen.
  assert.equal(page.root.querySelector('#fx-cops-head').textContent, `${C.operations} 3`);
  assert.deepEqual(page.all('.fx-change .fx-fgroup').map((el) => el.dataset.key), ['node.create', 'artifact.create', 'attempts', 'warnings']);
  assert.equal(group(page, 'node.create').querySelector('h5').textContent, `${C.group(O.entity.node, S.focus.action.create)} 2`);
  assert.deepEqual(texts(group(page, 'attempts').querySelectorAll('.fx-attempt .fx-title')), [O.execution.committed]);
  assert.equal(group(page, 'warnings').querySelector('.note').textContent, C.noWarnings);
  await page.press(at(page, 'otarget', 'node.create/0'));
  const node = OF_BATCH.operations.groups[0].rows[0];
  assert.equal(page.nav.read(), focusAddress(node.id));
  assert.equal(page.calls.lenses.at(-1).entry, 'change');
  assert.deepEqual(page.calls.details.at(-1), [node.id, { tab: 'history' }]);
  await page.back();
  await page.press(at(page, 'otarget', 'artifact.create/0'));
  assert.equal(page.nav.read(), fileAddress(OF_BATCH.operations.groups[1].rows[0].id));
  await page.back();
  await page.press(page.act('cbatch')[0]);
  assert.equal(page.nav.read(), otherAddress('batch', 'b_one'));
  page.done();
});

test('ChangeSet Focus links what it reverts and what reverts it, both ways; a ChangeSet the history no longer has is named, not linked; an unreadable target is text', async (t) => {
  let page = mount(t);
  await page.open(otherAddress('change', REVERT.target.id));
  assert.equal(fact(page, C.reverts), `${C.revertsTo} ${REVERT.reverts.to.id}`);
  assert.equal(fact(page, C.batch), C.noBatch);
  assert.equal(page.all('.fx-gone').length, 1);
  assert.equal(page.root.querySelector('.fx-gone').textContent, `${REVERT.operations.groups[0].rows[0].id}${C.unreadable}`);
  assert.equal(page.act('otarget').length, 0);
  await page.press(page.act('revto')[0]);
  assert.equal(page.nav.read(), otherAddress('change', REVERTED.target.id));
  assert.equal(fact(page, C.reverts), `${C.revertedBy} ${REVERT.target.id}`);
  assert.equal(fact(page, C.batch), `b_rev (${O.batchState.reverted})`);
  await page.press(page.act('revby')[0]);
  assert.equal(page.nav.read(), otherAddress('change', REVERT.target.id));
  page.done();
  page = mount(t);
  put(page, 'change', REVERT.target.id, sample('change', 'a revert')).reverts.to.available = false;
  await page.open(otherAddress('change', REVERT.target.id));
  assert.equal(fact(page, C.reverts), `${C.revertsTo} ${REVERT.reverts.to.id} ${C.notAvailable}`);
  assert.equal(page.act('revto').length, 0);
  page.done();
  // Reverted by more than six: six links and how many more.
  page = mount(t);
  const many = put(page, 'change', REVERTED.target.id, sample('change', 'a reverted ChangeSet'));
  many.reverts = { to: null, byTotal: 8, by: Array.from({ length: 8 }, (_, i) => `chg_${String(i).repeat(32)}`) };
  await page.open(otherAddress('change', REVERTED.target.id));
  assert.equal(page.act('revby').length, ROWS);
  assert.ok(fact(page, C.reverts).endsWith(O.moreRows(2)));
  page.done();
});

test('ChangeSet Focus of a record that only a journal holds, of an attempt never applied, of a failed record with no journal, and of an approval not required', async (t) => {
  let page = mount(t);
  put(page, 'change', OF_BATCH.target.id, sample('change', 'a ChangeSet of a batch')).target.source = 'journal';
  await page.open(otherAddress('change', OF_BATCH.target.id));
  assert.equal(page.all('.fx-change > .meta > *')[3].textContent, C.source.journal);
  page.done();
  page = mount(t);
  const attempt = sample('change', 'a rolled-back attempt').result;
  await page.open(otherAddress('change', attempt.target.id));
  assert.deepEqual(texts(page.all('.fx-change > .meta > *')), [O.kind.change, C.status.planned, O.execution.rolled_back, C.source.attempt]);
  assert.equal(fact(page, C.approval), S.focus.approval.status.pending);
  assert.deepEqual(texts(group(page, 'warnings').querySelectorAll('.fx-text')), attempt.warnings.rows);
  assert.equal(page.root.querySelector('.fx-ctimes').textContent.split(' · ').length, 2, 'never applied: no time of it');
  page.done();
  page = mount(t);
  const failed = sample('change', 'a failed record').result;
  await page.open(otherAddress('change', failed.target.id));
  assert.equal(fact(page, C.requestHash), C.noHash);
  assert.equal(group(page, 'attempts').querySelector('.note').textContent, C.noAttempts);
  assert.equal(fact(page, C.batch), `b_fail (${O.batchState.status_failed})`);
  page.done();
  page = mount(t);
  put(page, 'change', OF_BATCH.target.id, sample('change', 'a ChangeSet of a batch')).approval = { status: 'not_required', approvedBy: null, approvedAt: null, approvedVia: null };
  await page.open(otherAddress('change', OF_BATCH.target.id));
  assert.equal(fact(page, C.approval), S.focus.approval.status.not_required);
  page.done();
});

test('a rejected Edge among the targets of the ChangeSet that created it has its own mark and its word on the screen, never ◌ or "?"', async (t) => {
  // The sample is the real route's answer for a ChangeSet whose Edge a later ChangeSet rejected.
  const page = mount(t, { nodes: withLedgerNodes() });
  const made = sample('change', 'a ChangeSet that created a rejected Edge').result;
  const rows = made.operations.groups.find((found) => found.entity === 'edge' && found.action === 'create').rows;
  assert.equal(rows[0].edge.status, 'rejected');
  await page.open(otherAddress('change', made.target.id));
  const edge = at(page, 'otarget', 'edge.create/0');
  assert.equal(edge.querySelector('.fx-st').textContent, '✕');
  assert.equal(edge.querySelector('.fx-stw').textContent.trim(), S.edgeStatus.rejected, 'the word stands beside the mark');
  assert.ok(!/[◌●?]/.test(edge.textContent), 'neither the mark of another status nor the mark of none');
  assert.equal(KO.edgeStatus.rejected, '거절됨', 'and it has its word in Korean');
  // A confirmed or suggested Edge keeps its everyday mark, its word for a screen reader.
  const review = sample('change', 'a review ChangeSet').result;
  await page.open(otherAddress('change', review.target.id));
  const [suggested] = page.act('otarget');
  assert.equal(suggested.querySelector('.fx-st').textContent, '◌');
  assert.equal(suggested.querySelector('.sr-only').textContent.trim(), S.edgeStatus.suggested);
  page.done();
});

test('an Edge of a ChangeSet opens the Node it starts from; the input batch of a ChangeSet without a ledger is the line that starts the server with one, or why it cannot be read', async (t) => {
  let page = mount(t, { nodes: withLedgerNodes() });
  const review = sample('change', 'a review ChangeSet').result;
  await page.open(otherAddress('change', review.target.id));
  const [edge] = page.act('otarget');
  assert.equal(edge.getAttribute('title'), C.edgeTitle('PRD-004'));
  assert.ok(edge.textContent.includes('depends_on →') && edge.textContent.endsWith('UX-005'));
  await page.press(edge);
  assert.equal(page.nav.read(), focusAddress(review.operations.groups[0].rows[0].edge.from.id));
  page.done();
  page = mount(t);
  page.srv.source.ledger = 'none';
  await page.open(otherAddress('change', OF_BATCH.target.id));
  assert.equal(page.title().textContent, OF_BATCH.target.id, 'a ChangeSet is of the history: it shows without a ledger');
  assert.ok(fact(page, C.batch).startsWith(`${C.batchNoLedger} inspan gui --ledger`));
  page.done();
  page = mount(t);
  put(page, 'change', OF_BATCH.target.id, sample('change', 'a ChangeSet of a batch')).batch = { state: 'unreadable', id: null, batchState: null, cli: null };
  await page.open(otherAddress('change', OF_BATCH.target.id));
  assert.equal(fact(page, C.batch), C.batchUnreadable);
});

test('ChangeSet Focus at the limits: one group of 600 operations shows 6 and opens at its group route; the groups past those the answer carries are said and each opens its rows', async (t) => {
  let page = mount(t);
  const big = sample('change', 'a ledger at the limits: a ChangeSet of 600 operations').result;
  await page.open(otherAddress('change', big.target.id));
  assert.equal(group(page, 'node.create').querySelectorAll('[data-act=otarget]').length, ROWS);
  await page.press(at(page, 'fmore', 'node.create'));
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/change/${big.target.id}/group?group=node.create&offset=0&limit=${PAGE}`);
  assert.equal(group(page, 'node.create').querySelector('.fx-pager .sub').textContent, G.range(1, ROWS, ROWS), 'the stand-in lists the rows the answer carries');
  assert.equal(fact(page, C.requestHash), C.noHash);
  page.done();
  page = mount(t);
  // The real route under a cap of 2 groups: 2 groups with their rows, 2 more by name and number (`more`), the cut said.
  const crowd = sample('change', 'a ledger at the limits: a ChangeSet of more operation groups than lines (two here)').result;
  const restore = structuredClone(crowd.operations.groups[0].rows); // the stand-in has no rows of a group the answer leaves out: these stand for them
  page.srv.source.pages.set(`changeGroup/${crowd.target.id}/node.restore`, restore);
  await page.open(otherAddress('change', crowd.target.id));
  const keys = page.all('.fx-change .fx-fgroup').map((el) => el.dataset.key).filter((key) => key.includes('.'));
  assert.deepEqual(keys, [...crowd.operations.groups, ...crowd.operations.more].map((found) => `${found.entity}.${found.action}`));
  for (const found of crowd.operations.groups) assert.equal(group(page, `${found.entity}.${found.action}`).querySelectorAll('[data-act=otarget]').length, ROWS);
  for (const found of crowd.operations.more) {
    const key = `${found.entity}.${found.action}`;
    assert.equal(group(page, key).querySelector('h5').textContent, `${C.group(O.entity[found.entity], S.focus.action[found.action])} ${found.total}`);
    assert.equal(group(page, key).querySelectorAll('[data-act=otarget]').length, 0, 'a group past those carried has no rows here');
    assert.equal(at(page, 'fmore', key).textContent, G.more(found.total));
  }
  assert.equal(page.root.querySelector('.fx-cmore').textContent, C.moreGroups(2));
  assert.equal(page.root.querySelector('.fx-change > .fx-cut').textContent, [C.groupsCut(2, 4), ...ledgerCutWords(crowd.cut)].join(' '));
  assert.ok(!page.root.querySelector('.fx-change > .fx-cut').textContent.includes('null'), 'chars null: no text was cut, and nothing says so');
  await page.press(at(page, 'fmore', 'node.restore'));
  assert.equal(page.srv.sourcePaths().at(-1), `/api/focus/change/${crowd.target.id}/group?group=node.restore&offset=0&limit=${PAGE}`);
  assert.equal(group(page, 'node.restore').querySelectorAll('[data-act=otarget]').length, restore.length);
  assert.equal(group(page, 'node.restore').querySelector('.fx-pager .sub').textContent, G.range(1, restore.length, restore.length));
  assert.deepEqual(page.srv.faults, []);
  page.done();
  // An answer that carries more than 20 groups: 20 with their rows, the rest by name and number.
  page = mount(t);
  const wide = put(page, 'change', OF_BATCH.target.id, sample('change', 'a ChangeSet of a batch'));
  const [nodes] = wide.operations.groups;
  wide.operations = { total: 25 * 2, groupsTotal: 25, groups: Array.from({ length: 25 }, (_, i) => ({ ...nodes, action: `act${i}`, total: 2 })), more: [] };
  await page.open(otherAddress('change', OF_BATCH.target.id));
  const drawn = page.all('.fx-fgroup').filter((el) => el.dataset.key.startsWith('node.'));
  assert.equal(drawn.length, 25);
  assert.equal(drawn.filter((el) => el.querySelector('[data-act=otarget]')).length, values.groupsMax);
  assert.equal(page.root.querySelector('.fx-cmore').textContent, C.moreGroups(5));
  overCap(page);
});

// --- the most a screen of the ledger draws ------------------------------------------------------------------
// The largest answer of each route: every list at its cap of the contract, with texts short enough that the
// answer stays within the bytes and the rows of a Focus answer (the stand-in faults one that does not). A row
// is every list item and table row of the screen (the path is in the bar, as on the page), a line is a group's
// static line; a screen of the tab draws at most focusRows rows and groupsMax lines (docs/gui.md: 170 and 20).

const many = (n, make) => Array.from({ length: n }, (_, i) => make(i));
const pad = (n, width = 3) => String(n).padStart(width, '0');
const drawn = (page) => ({ rows: page.all('li').length + page.all('tbody tr').length, lines: page.all('.fx-line').length });
const within = (page, words) => {
  const { rows, lines } = drawn(page);
  assert.ok(rows <= values.focusRows, `${words}: ${rows} rows`);
  assert.ok(lines <= values.groupsMax, `${words}: ${lines} lines`);
  return rows;
};

test('document Focus at its largest draws at most 170 rows and 20 lines, also with a layer opened into a page of 50', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('doc', 'a document in every state');
  const doc = answer.result;
  const [section] = doc.open.rows;
  const [node] = doc.nodes.layers[0].rows;
  Object.assign(doc.states, { pending: 5, batched: 2, deferred: 2 });
  doc.open = { total: 9, rows: many(ROWS, (i) => ({ ...section, id: `sec_${pad(i, 16)}`, heading: `h${i}` })) };
  doc.nodes = { total: 63, exact: 63, approximate: 0, layers: values.layers.map((layer) => ({ layer, total: 9, exact: 9, approximate: 0, line: 'solid',
    rows: many(ROWS, (i) => ({ ...node, id: `n_${layer.toLowerCase()}_${pad(i)}`, key: `K${layer[1]}-${pad(i)}`, title: 't', layer, exact: true })) })) };
  doc.batches = { total: 9, rows: many(ROWS, (i) => ({ ...doc.batches.rows[0], id: `b_${pad(i)}` })) };
  doc.questions = { total: 9, blocking: 0, rows: many(ROWS, (i) => ({ ...doc.questions.rows[1], id: `q_${pad(i)}`, text: 'q' })) };
  put(page, 'doc', doc.target.id, answer);
  page.srv.source.pages.set(`docGroup/${doc.target.id}/L3`, many(60, (i) => ({ ...node, id: `n_page_${pad(i)}`, key: `PG-${pad(i)}`, layer: 'L3', exact: true })));
  await page.open(otherAddress('doc', doc.target.id));
  const carried = ROWS * (3 + values.layers.length); // the open sections, the seven layers, the batches and the questions
  for (const layer of values.layers) assert.equal(group(page, layer).querySelectorAll('[data-act=orow]').length, ROWS, layer);
  assert.ok(within(page, 'closed') >= carried, 'every row the answer carries is drawn');
  assert.equal(drawn(page).lines, values.layers.length, 'one line a layer');
  await page.press(at(page, 'fmore', 'L3'));
  assert.equal(group(page, 'L3').querySelectorAll('[data-act=orow]').length, PAGE);
  assert.ok(within(page, 'a layer opened') >= carried - ROWS + PAGE);
  page.done();
});

test('input batch Focus at its largest draws at most 170 rows and 20 lines, also with a list opened into a page of 50', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('batch', 'a batch reflected');
  const batch = answer.result;
  const [first] = batch.sections.groups;
  batch.sections = { total: values.batchGroupsMax * 9, documents: values.batchGroupsMax, groups: many(values.batchGroupsMax, (g) => ({ document: { ...first.document, id: `f_${pad(g, 16)}`, path: `d${g}.md` },
    total: 9, rows: many(ROWS, (i) => ({ ...first.rows[0], id: `sec_${pad(g * 10 + i, 16)}`, heading: 'h' })) })) };
  batch.nodes = { ...batch.nodes, created: 9, written: 9, total: 9, rows: many(ROWS, (i) => ({ ...batch.nodes.rows[0], id: `n_${pad(i)}`, key: `K-${pad(i)}`, title: 't' })) };
  batch.questions = { total: 9, blocking: 0, rows: many(ROWS, (i) => ({ ...batch.questions.rows[1], id: `q_${pad(i)}`, text: 'q' })) };
  batch.assumptions = { total: 9, rows: many(ROWS, (i) => `a${i}`) };
  batch.retired = { total: 9, rows: many(ROWS, (i) => ({ proposalId: `prop_${i}`, changeSetId: `chg_${pad(i, 32)}`, executionStatus: null })) };
  put(page, 'batch', batch.target.id, answer);
  page.srv.source.pages.set(`batchGroup/${batch.target.id}/nodes`, many(60, (i) => ({ ...batch.nodes.rows[0], id: `n_page_${pad(i)}`, key: `PG-${pad(i)}` })));
  await page.open(otherAddress('batch', batch.target.id));
  const carried = ROWS * (values.batchGroupsMax + 4); // the sections of 12 documents, the Nodes, the questions, the assumptions and the retired Proposals
  assert.equal(page.all('.fx-fgroup').filter((el) => el.dataset.key.startsWith('sections/')).length, values.batchGroupsMax);
  assert.ok(within(page, 'closed') >= carried, 'every row the answer carries is drawn');
  await page.press(at(page, 'fmore', 'nodes'));
  assert.equal(group(page, 'nodes').querySelectorAll('[data-act=orow]').length, PAGE);
  assert.ok(within(page, 'the Nodes opened') >= carried - ROWS + PAGE);
  page.done();
});

test('ChangeSet Focus at its largest draws at most 170 rows and 20 lines with every group closed', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('change', 'a ChangeSet of a batch');
  const change = answer.result;
  const [row] = change.operations.groups[0].rows;
  const pairs = values.entities.flatMap((entity) => values.actions.map((action) => [entity, action])).slice(0, values.groupsMax);
  change.operations = { total: values.groupsMax * 9, groupsTotal: values.groupsMax, more: [], groups: pairs.map(([entity, action], g) => ({ entity, action, total: 9,
    rows: many(ROWS, (i) => ({ ...row, id: `n_${pad(g * 10 + i)}`, node: { key: `K-${pad(g * 10 + i)}`, title: 't', layer: 'L2' } })) })) };
  change.attempts = { total: 9, rows: many(ROWS, (i) => ({ ...change.attempts.rows[0], transactionId: `tx_${pad(i)}` })) };
  change.warnings = { total: 9, rows: many(ROWS, (i) => `w${i}`) };
  put(page, 'change', change.target.id, answer);
  await page.open(otherAddress('change', change.target.id));
  const carried = ROWS * (values.groupsMax + 2); // 20 groups of operations, the attempts and the warnings
  for (const [entity, action] of pairs) assert.equal(group(page, `${entity}.${action}`).querySelectorAll('[data-act=otarget]').length, ROWS);
  assert.ok(within(page, 'closed') >= carried, 'every row the answer carries is drawn');
  page.done();
});

test('ChangeSet Focus at its largest draws at most 170 rows and 20 lines with any list opened into a page of 50, and every row keeps its way', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('change', 'a ChangeSet of a batch');
  const change = answer.result;
  const [row] = change.operations.groups[0].rows;
  const pairs = values.entities.flatMap((entity) => values.actions.map((action) => [entity, action]));
  const [carried, past] = [pairs.slice(0, values.groupsMax), pairs.slice(values.groupsMax, values.groupsMax + 2)];
  const target = (name, i) => ({ ...row, id: `n_${name}_${pad(i)}`, node: { key: `K-${pad(i)}`, title: 't', layer: 'L2' } });
  change.operations = { total: (values.groupsMax + 2) * 9, groupsTotal: values.groupsMax + 2, more: past.map(([entity, action]) => ({ entity, action, total: 9 })),
    groups: carried.map(([entity, action], g) => ({ entity, action, total: 9, rows: many(ROWS, (i) => target(g, i)) })) };
  change.cut = { rows: ROWS, chars: null, groups: past.length };
  change.attempts = { total: 9, rows: many(ROWS, (i) => ({ ...change.attempts.rows[0], transactionId: `tx_${pad(i)}` })) };
  change.warnings = { total: 9, rows: many(ROWS, (i) => `w${i}`) };
  put(page, 'change', change.target.id, answer);
  const keys = [...[...carried, ...past].map(([entity, action]) => `${entity}.${action}`), 'attempts', 'warnings'];
  for (const key of keys.slice(0, -2)) page.srv.source.pages.set(`changeGroup/${change.target.id}/${key}`, many(60, (i) => target(`p${key.length}`, i)));
  page.srv.source.pages.set(`changeGroup/${change.target.id}/attempts`, many(60, (i) => ({ ...change.attempts.rows[0], transactionId: `tx_p${pad(i)}` })));
  page.srv.source.pages.set(`changeGroup/${change.target.id}/warnings`, many(60, (i) => ({ text: `v${i}` })));
  await page.open(otherAddress('change', change.target.id));
  const rowsOf = (key) => group(page, key).querySelectorAll('li').length;
  const closedRows = (key) => (past.some(([entity, action]) => key === `${entity}.${action}`) ? 0 : ROWS); // a group past the 20 draws no rows
  const closed = keys.reduce((sum, key) => sum + closedRows(key), 0);
  assert.equal(within(page, 'closed'), ROWS * (values.groupsMax + 2), 'every row the answer carries is drawn');
  // Opened: the page draws its 50 rows and the lists at the end of the screen give what is over 170; each
  // keeps its +N ▸ (the answer's total less the rows drawn), so that every row is a press away.
  const opened = async (key, words) => {
    await page.press(at(page, 'fmore', key));
    assert.equal(rowsOf(key), PAGE, words);
    assert.ok(closed - closedRows(key) + PAGE > values.focusRows, `${words}: every list whole would be over the cap`);
    assert.ok(within(page, words) >= values.focusRows - ROWS, `${words}: the screen is full`);
    const others = keys.filter((other) => other !== key);
    assert.ok(others.some((other) => rowsOf(other) < closedRows(other)), `${words}: a list gives its rows`);
    for (const other of others) assert.equal(at(page, 'fmore', other).textContent, G.more(9 - rowsOf(other)), `${words}: ${other} keeps its way`);
  };
  await opened(keys[0], 'a group of operations opened');
  assert.equal(rowsOf('warnings'), 0, 'the warnings, last on the screen, give their 6');
  await opened('warnings', 'the warnings, which gave their rows, opened');
  await opened(keys[values.groupsMax], 'a group past the 20 opened');
  await opened('attempts', 'the attempts opened');
  await page.press(at(page, 'fclose', 'attempts'));
  assert.equal(within(page, 'folded'), closed, 'folded: every list draws its rows again');
  page.done();
});

// --- the screens' states, addresses and late answers --------------------------------------------------------

test('an id no screen of the ledger has: in words, with the search and the list of its kind', async (t) => {
  // browser-use-1: "Every document ›" opens every document of the index (`every=true`), not the default view of the documents with an open section.
  for (const [kind, id, list] of [['doc', 'f_0000000000000000', { kind: 'documents', every: 'true' }], ['batch', 'b_nowhere', { kind: 'batches' }],
    ['change', 'chg_nowhere', { kind: 'changes' }]]) {
    const page = mount(t);
    await page.open(otherAddress(kind, id));
    assert.equal(page.title().textContent, O[kind].unknown, kind);
    assert.equal(page.root.querySelector('.fx-start.unknown code').textContent, id);
    assert.equal(page.live(), O[kind].unknown);
    await page.press(page.act('olist')[0]);
    assert.deepEqual(page.calls.lists, [list], kind);
    assert.equal(findAddress(list), { doc: '#find/documents?every=true', batch: '#find/batches', change: '#find/changes' }[kind]);
    await page.press(page.act('search')[0]);
    assert.equal(page.calls.search, 1);
    assert.deepEqual(page.calls.failures, [], 'an unknown id is no failure');
    page.done();
  }
});

test('without a ledger, document and input batch Focus say so with the line that starts the server with one; a ledger that cannot be read: why', async (t) => {
  for (const kind of ['doc', 'batch']) {
    const id = kind === 'doc' ? EVERY.target.id : 'b_one';
    let page = mount(t);
    page.srv.source.ledger = 'none';
    await page.open(otherAddress(kind, id));
    assert.equal(page.title().textContent, O.noLedger);
    assert.equal(page.root.querySelector('.fx-start.noledger .fx-lead').textContent, O.noLedgerLead);
    assert.ok(page.root.querySelector('.fl-cli .cli').textContent.startsWith('inspan gui --ledger'));
    assert.equal(page.live(), O.noLedger);
    assert.ok(!page.root.textContent.includes(' 0'), 'no number where the ledger says nothing');
    page.done();
    // No sample of input batch Focus has a ledger that cannot be read: document Focus's answer stands for it.
    page = mount(t);
    put(page, kind, id, sample('doc', 'a ledger that cannot be read'));
    await page.open(otherAddress(kind, id));
    assert.equal(page.title().textContent, O.unreadable);
    assert.equal(page.root.querySelector('.fx-start.unreadable .fx-lead').textContent, O.unreadableLead);
    assert.ok(page.root.querySelector('.fx-start.unreadable').textContent.includes('INVALID_INPUT Expecting property name'));
    assert.equal(page.live(), O.unreadable);
    assert.deepEqual(page.srv.faults, kind === 'doc' ? [] : ['gui.unavailable.cli is null; the samples have string', 'gui.unavailable.error is object; the samples have null']);
  }
});

test('a screen of the ledger that could not be read: the error and [Try again], which reads it again', async (t) => {
  for (const [kind, id] of [['doc', EVERY.target.id], ['batch', 'b_one'], ['change', OF_BATCH.target.id]]) {
    const page = mount(t);
    page.srv.errors.set(`${id}/${kind}`, { code: 'INTERNAL', message: 'down', status: 500 });
    await page.open(otherAddress(kind, id));
    assert.ok(page.root.querySelector('.fx-start.failed').textContent.includes(O[kind].failedLead), kind);
    assert.deepEqual(page.calls.failures, ['INTERNAL']);
    page.srv.errors.delete(`${id}/${kind}`);
    await page.press(page.act('retry')[0]);
    assert.equal(page.root.querySelector('.fx-start'), null);
    same(page.dom.document.activeElement, page.title());
    page.done();
  }
});

test('the addresses of the three screens: a reload reads the screen again, Back and Forward move between them and the Node, and nothing else is asked', async (t) => {
  for (const [kind, id, title] of [['doc', EVERY.target.id, 'DESIGN.md'], ['batch', 'b_one', 'b_one'], ['change', OF_BATCH.target.id, OF_BATCH.target.id]]) {
    const page = mount(t, { hash: otherAddress(kind, id) });
    await page.open();
    assert.equal(page.title().textContent, title, kind);
    assert.deepEqual(page.srv.order, [`/api/focus/${kind}/${id}`]);
    page.done();
  }
  const page = mount(t);
  await page.open(focusAddress(WHOLE.result.target.id));
  await page.press(page.act('srcbatch')[0]);
  await page.press(page.act('bchange')[0]);
  assert.deepEqual(page.nav.hashes(), ['', focusAddress(WHOLE.result.target.id), otherAddress('batch', 'b_one'), otherAddress('change', ONE.change.id)]);
  await page.back();
  assert.equal(page.title().textContent, 'b_one');
  await page.back();
  assert.equal(page.title().textContent, WHOLE.result.target.title);
  await page.back(2);
  assert.equal(page.title().textContent, ONE.change.id);
  assert.equal(page.srv.order.filter((path) => path === `/api/focus/change/${ONE.change.id}`).length, 2, 'Forward reads the screen it returns to');
  page.done();
});

test('a late answer of a screen of the ledger, or of its group, does nothing; "model changed" reads the screen again, or marks it to be read behind another tab', async (t) => {
  const page = mount(t);
  page.srv.holdSource();
  await page.open(otherAddress('batch', 'b_one'));
  await page.open(otherAddress('doc', EVERY.target.id));
  await page.srv.releaseSource(0); // the batch comes after the viewer went on
  assert.equal(page.title().textContent, EVERY.target.id);
  assert.ok(page.root.querySelector('.fx-file.reading'));
  assert.equal(page.calls.snapshots.length, 0);
  await page.srv.freeSource();
  assert.equal(page.title().textContent, 'DESIGN.md');
  // A page of a group that comes after the group was folded.
  page.srv.holdSource();
  await page.press(at(page, 'fmore', 'pending'));
  await page.press(at(page, 'fclose', 'pending') || at(page, 'fmore', 'pending'));
  assert.equal(page.screen.other.open, null);
  await page.srv.freeSource();
  assert.equal(page.screen.other.open, null);
  assert.equal(group(page, 'pending'), null);
  // "model changed": the screen is read again; behind another tab it waits to be shown.
  const asked = page.srv.order.length;
  page.screen.reload();
  await settled();
  assert.deepEqual(page.srv.order.slice(asked), [`/api/focus/doc/${EVERY.target.id}`]);
  page.calls.open = false;
  page.screen.reload();
  await settled();
  assert.equal(page.srv.order.length, asked + 1, 'nothing is read behind another tab');
  assert.equal(page.screen.other.stale, true);
  page.done();
});

test('an answer of a screen of the ledger made from another snapshot lights "model changed"', async (t) => {
  const page = home.mount(t, { hash: otherAddress('batch', 'b_one') });
  await page.read();
  assert.equal(page.focusRoot.querySelector('[data-act=title]').textContent, 'b_one');
  assert.equal(page.changed.hidden, true, 'the stand-in answers of the snapshot the page stands on');
  const doc = sample('doc', 'a document in every state');
  doc.gui.snapshotHash = 'c'.repeat(64);
  page.p1.source.answers.set(`doc/${EVERY.target.id}`, doc);
  await page.open(otherAddress('doc', EVERY.target.id));
  assert.equal(page.focusRoot.querySelector('[data-act=title]').textContent, 'DESIGN.md');
  assert.equal(page.changed.hidden, false);
  page.done();
});
