// The Home and Find contract held to itself: every sample of home-contract.json passes the checks of
// home-contract.mjs, and each check faults what it is there for. The real routes and the server's rules
// for the same lists (with the cases of `items`) are held to the same file by tests/test_gui_home.py.
import assert from 'node:assert/strict';
import test from 'node:test';

import { CONTRACT, answerFaults, errorSample, itemCases, requestFaults, routeOf, sample, strict } from './home-contract.mjs';
import { CONTRACT as SOURCE, requestFaults as sourceRequestFaults } from './source-contract.mjs';

const { values } = CONTRACT;
const HOME = '/api/home';
const FIND = '/api/find';
const LISTS = Object.keys(CONTRACT.routes).filter((name) => name !== 'home');
const full = () => sample('home', 'a model with code, rules and broken records on a server with a ledger');
const homeFaults = (change) => {
  const answer = full();
  change(answer.result, answer);
  return answerFaults('home', answer);
};
const listFaults = (kind, name, change, request) => {
  const answer = sample(kind, name);
  change(answer.result, answer);
  return answerFaults(kind, answer, request);
};
// The request an answer of a list answers: its kind, the arguments it echoes, its offset and limit.
const requestOf = ({ result }) => ({ path: FIND,
  params: { kind: result.kind, ...Object.fromEntries(Object.entries(result.query).filter(([, value]) => value !== null)), offset: result.offset, limit: result.limit } });

test('every sample is an answer the contract allows, and a request for it is one too', () => {
  for (const [route, { samples }] of Object.entries(CONTRACT.routes)) {
    for (const name of Object.keys(samples)) {
      const answer = sample(route, name);
      assert.deepEqual(answerFaults(route, answer), [], `${route}: ${name}`);
      if (route === 'home') continue;
      const request = requestOf(answer);
      assert.deepEqual(requestFaults(request.path, request.params), [], `${route}: ${name}`);
      assert.deepEqual(answerFaults(route, answer, request), [], `${route}: ${name}`);
    }
  }
  for (const [name, { status, body }] of Object.entries(CONTRACT.errors)) {
    assert.ok(status >= 400 && status < 500 && body.error.code && body.error.message, name);
    assert.deepEqual(errorSample(name), { status, body });
  }
  assert.throws(() => sample('home', 'no such sample'), /has no sample/);
  assert.throws(() => sample('lenses', 'no such route'), /has no sample/);
  assert.throws(() => errorSample('no such error'), /has no error/);
});

test('the routes are Home and the nine kinds, all GET; the review queue is not of this contract', () => {
  assert.equal(routeOf(HOME), 'home');
  assert.deepEqual(LISTS, values.kinds);
  assert.equal(LISTS.length, 9);
  for (const kind of LISTS) assert.equal(routeOf(FIND, { kind }), kind);
  assert.equal(routeOf(HOME, {}, 'POST'), null);
  assert.equal(routeOf(FIND, { kind: 'nodes' }, 'POST'), null);
  for (const kind of ['suggested_edges', 'documents', 'changes', 'lenses', '', undefined]) {
    assert.equal(routeOf(FIND, { kind }), null, String(kind));
    assert.deepEqual(requestFaults(FIND, { kind }), [`${FIND} kind=${kind} is no route of home-contract.json`]);
  }
  assert.deepEqual(requestFaults('/api/home/cells'), ['/api/home/cells is no route of home-contract.json']);
  assert.deepEqual(requestFaults(HOME, {}, { method: 'POST' }), [`POST ${HOME} is no route of home-contract.json`]);
});

test('a request is faulted for an argument the kind does not take, a missing one and a value outside the lists', () => {
  assert.deepEqual(requestFaults(HOME), []);
  assert.deepEqual(requestFaults(HOME, { layer: 'L1' }), ['home does not take "layer"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes' }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L6', col: 'implements', mark: 'none', offset: 50, limit: 50 }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L6', mark: 'suggested' }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', col: 'L1', mark: 'confirmed' }), ['col needs row', 'mark needs row']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L2', col: 'L1' }), ['col needs mark']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'broken' }), ['row=broken is not one of L0, L1, L2, L3, L4, L5, L6']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L2', col: 'L1', mark: 'none' }), ['a layer cell has no none number']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L2', col: 'follows', mark: 'none' }), ['a cell of follows has no none number']);
  assert.deepEqual(requestFaults(FIND, { kind: 'nodes', row: 'L2', col: 'related_to', mark: 'confirmed' }).length, 1);
  assert.deepEqual(requestFaults(FIND, { kind: 'features', row: 'L6' }), ['features does not take "row"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'features', code: 'missing' }), ['code=missing is not one of confirmed, unconfirmed']);
  assert.deepEqual(requestFaults(FIND, { kind: 'rules', judgement: 'follows' }), ['judgement=follows is not one of deviates']);
  assert.deepEqual(requestFaults(FIND, { kind: 'files' }), ['files needs "rule"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'files', rule: '../config' }), ['rule=../config is no Node ID']);
  assert.deepEqual(requestFaults(FIND, { kind: 'files', rule: 'n_rule_api', judgement: 'outside' }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'gaps', gap: 'suggested' }), ['gap=suggested is not one of isolated, suggested_only, missing, disputed']);
  assert.deepEqual(requestFaults(FIND, { kind: 'workflows', view: 'queue' }), ['workflows does not take "view"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'suggested', row: 'L1', col: 'L0', mark: 'suggested' }), ['suggested does not take "mark"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids' }), ['ids needs "item"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'everything' }).length, 1);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'noCode', ids: 'n_a,n_b' }), ['ids does not take "ids"'], 'no ID list is in a request');
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'noCode', file: 'f_3b1c9d0e7a2f4c55' }), ['item noCode does not take "file"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'document' }), ['item document needs "file"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'document', file: 'f_3b1c9d0e7a2f4c55', row: 'L1' }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'change', change: 'cs/../x' }), ['change=cs/../x is no ChangeSet ID']);
  assert.deepEqual(requestFaults(FIND, { kind: 'ids', item: 'change', change: 'cs_20261110_cart', row: 'L1' }), ['item change does not take "row"']);
  for (const limit of [0, 51, -1, 1.5, '50']) assert.deepEqual(requestFaults(FIND, { kind: 'gaps', limit }), [`limit=${limit} is not 1..50`]);
  for (const offset of [-1, 0.5, '0']) assert.deepEqual(requestFaults(FIND, { kind: 'gaps', offset }), [`offset=${offset} is not a count`]);
});

test('a Home answer is faulted for a field no sample shows and for numbers that cannot be true', () => {
  assert.deepEqual(homeFaults(() => {}), []);
  assert.deepEqual(homeFaults((result) => { result.matrix.total = 96; }), ['result.matrix.total is in no sample']);
  assert.deepEqual(homeFaults((result) => { delete result.launchers[0].unknown; }), ['result.launchers[] lacks "unknown", which every sample has']);
  assert.deepEqual(homeFaults((result) => { result.matrix.cells[0].confirmed = '3'; }), ['result.matrix.cells[].confirmed is string; the samples have number | null']);
  assert.match(homeFaults((result) => { result.matrix.cells.pop(); })[0], /95 cells; there are exactly 96/);
  assert.match(homeFaults((result) => { result.matrix.rows.reverse(); })[0], /not the 8 of the contract in order/);
  assert.match(homeFaults((result) => { result.matrix.columns[11] = 'related_to'; })[0], /not the 12 of the contract in order/);
  assert.match(homeFaults((result) => { [result.matrix.cells[0], result.matrix.cells[1]] = [result.matrix.cells[1], result.matrix.cells[0]]; })[0], /in row-major order it is L0\/L0/);
  const cell = (result, row, col) => result.matrix.cells[values.rows.indexOf(row) * 12 + values.columns.indexOf(col)];
  assert.match(homeFaults((result) => { cell(result, 'L2', 'L1').none = 0; })[0], /Core does not expect L1 of L2/, 'a layer cell has no none number');
  assert.match(homeFaults((result) => { cell(result, 'L2', 'implements').none = 1; })[0], /Core does not expect implements of L2/);
  assert.match(homeFaults((result) => { cell(result, 'L6', 'verifies').none = null; })[0], /Core expects verifies of L6/);
  assert.match(homeFaults((result) => { cell(result, 'L6', 'implements').none += 1; })[0], /do not add up to the row's nodes/);
  assert.match(homeFaults((result) => { cell(result, 'broken', 'L0').confirmed = 0; })[0], /a cell of the row broken is neutral/);
  assert.match(homeFaults((result) => { cell(result, 'L6', 'implements').review = { suggested: 1, related: 0, address: '#review/pair/L6-L6' }; })[0], /only a layer cell has a review entry/);
  assert.match(homeFaults((result) => { cell(result, 'L1', 'L0').review = { suggested: 0, related: 2, address: '#review/pair/L1-L0' }; })[0], /is not \{suggested >= 1/);
  assert.match(homeFaults((result) => { cell(result, 'L1', 'L0').review = { suggested: 2, related: 0, address: '#review/pair/L0-L1' }; })[0], /#review\/pair\/L1-L0/);
  assert.match(homeFaults((result) => { result.matrix.rows[3].bar.rest += 1; })[0], /do not add up to nodes/);
  assert.match(homeFaults((result) => { result.matrix.rows[7].nodes = 0; })[0], /the row broken has records/);
  assert.match(homeFaults((result) => { result.launchers.pop(); })[0], /not the 7 of the contract in order/);
  assert.match(homeFaults((result) => { result.launchers[0].opens = { kind: 'features' }; })[0], /launcher features opens/);
  assert.match(homeFaults((result) => { result.launchers[4].number = null; })[0], /number is null exactly when unknown says why/);
  assert.match(homeFaults((result) => { result.launchers[0].number = 11; })[0], /of=10 is not a count the number is within/);
  assert.match(homeFaults((result, answer) => { answer.gui.padding = 'x'.repeat(values.homeBytes); })[0], /gui.padding is in no sample/);
});

test('a list is faulted for a field no sample shows, rows out of order, and numbers that cannot be true', () => {
  const layer = 'the Nodes of one layer';
  assert.deepEqual(listFaults('nodes', layer, (result) => { result.rows[0].summary = 'x'; }), ['result.rows[].summary is in no sample']);
  assert.deepEqual(listFaults('nodes', layer, (result) => { delete result.rows[0].marks; }), ['result.rows[] lacks "marks", which every sample has']);
  assert.match(listFaults('nodes', layer, (result) => { result.rows.reverse(); })[0], /rows\[1\] is before rows\[0\] in the order of the contract/);
  assert.match(listFaults('nodes', layer, (result) => { result.total = 5; })[0], /2 rows from 0 of 5 with limit 50: it should be 5/);
  assert.match(listFaults('nodes', layer, (result) => { result.limit = 51; })[0], /limit=51 is not 1\.\.50/);
  assert.match(listFaults('nodes', layer, (result) => { result.head.title = 'nodes.all'; })[0], /is not the title of this list \(nodes.layer\)/);
  assert.match(listFaults('nodes', layer, (result) => { result.head.field = null; })[0], /null together/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[1].layer = 'L2'; })[0], /layer=L2 in a list of L1/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[0].why = { kind: 'item' }; })[0], /why.kind=item is not one of/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[0].marks.missing = ['verifies', 'implements']; })[0], /is not a part of implements, verifies in this order/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[1].marks.isolated = true; })[0], /both isolated and suggestedOnly/);
  assert.match(listFaults('nodes', layer, (result) => { result.cut = { chars: 40 }; })[0], /is not a step of the contract/);
  assert.match(listFaults('nodes', layer, (result) => { result.cut = { chars: 16 }; result.rows[0].title = 'x'.repeat(17); })[0], /title has more than 16 characters/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[0].key = 'K'.repeat(41); })[0], /key has more than 40 characters/);
  assert.match(listFaults('nodes', 'the Nodes of a layer cell', (result) => { result.rows[0].why.confirmed = 0; })[0], /counts 0 confirmed in a list of mark confirmed/);
  assert.match(listFaults('nodes', 'the Nodes of a code cell', (result) => { result.rows[0].why = { kind: 'layer' }; })[0], /a row of this cell has bindings/);
  assert.match(listFaults('features', 'every feature', (result) => { result.rows[0].layer = 'L5'; })[0], /in a list of L6/);
  assert.match(listFaults('workflows', 'the workflows', (result) => { result.rows[0].layer = 'L0'; })[0], /in a list of L1/);
  assert.match(listFaults('gaps', 'the isolated Nodes', (result) => { result.rows[0].marks.isolated = false; })[0], /has not the gap isolated/);
  assert.match(listFaults('gaps', 'every Node with a gap', (result) => { result.rows[0].marks.suggestedOnly = false; })[0], /has no gap/);
  assert.match(listFaults('suggested', 'those of one layer', (result) => { result.rows[0].review.address = '#review/node/n_other'; })[0], /is not the Review address of the Node/);
  assert.match(listFaults('rules', 'every rule', (result) => { result.rows[1].coverage.follows += 1; })[0], /coverage does not add up/);
  assert.match(listFaults('rules', 'the rules a file deviates from', (result) => { result.rows[0].why.deviating = 0; })[0], /no file deviates from it/);
  const files = 'the files in the scope of a rule';
  assert.match(listFaults('files', files, (result) => { result.rows[0].judgement = 'compliant'; })[0], /judgement=compliant is not one of/);
  assert.match(listFaults('files', files, (result) => { result.rows[1].bindingTotal = 9; })[0], /carries 2 of 9 bindings; it should carry 6/);
  assert.match(listFaults('files', files, (result) => { result.rows[1].why.matchedTotal = 5; })[0], /carries 2 of 5 globs/);
  assert.match(listFaults('files', files, (result) => { result.rows[0].why = { kind: 'bound' }; })[0], /why.kind=bound in a list of judgement null/);
  assert.match(listFaults('files', files, (result) => { result.rows[0].path = `x/${'y'.repeat(240)}`; })[0], /path has more than 240 characters/);
  assert.deepEqual(listFaults('files', files, (result) => { result.rows[0].line = 12; }), ['result.rows[].line is in no sample'], 'code is named by path and unit only');
  assert.match(listFaults('files', 'the files that deviate', (result) => { result.rows[0].judgement = 'follows'; })[0], /is not the one asked for/);
  assert.match(listFaults('broken', 'the broken records', (result) => { result.rows[0].entity = 'config'; })[0], /entity=config/);
  assert.match(listFaults('broken', 'the broken records', (result) => { result.rows[0].id = 'x'.repeat(81); })[0], /id has more than 80 characters/);
  assert.match(listFaults('broken', 'the broken records', (result) => { result.cut = { chars: 48 }; })[0], /result\.cut/, 'a page of broken records is never cut');
  for (const kind of values.kinds.filter((name) => name !== 'broken')) {
    const cut = sample(kind, 'a page whose texts were cut to stay within the cap');
    assert.deepEqual([cut.result.cut, answerFaults(kind, cut)], [{ chars: 48 }, []], `${kind}: every list but the broken records can be cut`);
  }
  assert.match(listFaults('ids', 'the Nodes of one layer of a source document', (result) => { result.rows[0].layer = 'L2'; })[0], /in a list of L1/);
  assert.match(listFaults('nodes', layer, (result) => { result.rows[0].title = '가'.repeat(30000); })[0], /bytes; the most is 65536/);
  const request = requestOf(sample('nodes', layer));
  assert.deepEqual(listFaults('nodes', layer, () => {}, request), []);
  assert.deepEqual(listFaults('nodes', layer, (result) => { result.query.row = 'L2'; result.rows = []; result.total = 0; }, request), ['the answer has row=L2, the request row=L1']);
  assert.deepEqual(listFaults('nodes', layer, (result) => { result.offset = 50; result.rows = []; }, request), ['the answer has offset=50, the request offset=0']);
  assert.deepEqual(answerFaults('gaps', sample('nodes', layer)).slice(0, 1), ['result.query lacks "gap", which every sample has'], 'a list of one kind is not an answer of another');
});

test('the head of a list names what the list is a list of where the arguments name it by an ID alone', () => {
  const files = 'the files in the scope of a rule';
  const document = 'the Nodes of a source document';
  assert.deepEqual(sample('files', files).result.head.subject, { kind: 'node', id: 'n_rule_api', key: 'RULE-001', title: 'API 호출은 api 폴더에서만', layer: 'L5' });
  assert.deepEqual(sample('ids', document).result.head.subject, { kind: 'document', id: 'f_3b1c9d0e7a2f4c55', path: 'docs/spec/주문.md' });
  // Every other list has none: a cell is named by its row, column and mark, a ChangeSet by its ID.
  for (const kind of values.kinds) {
    for (const [name, { result }] of Object.entries(CONTRACT.routes[kind].samples)) {
      const wanted = kind === 'files' ? 'node' : kind === 'ids' && result.query.item === 'document' ? 'document' : null;
      assert.equal(result.head.subject ? result.head.subject.kind : null, wanted, `${kind}: ${name}`);
    }
  }
  assert.deepEqual(listFaults('nodes', 'the Nodes of one layer', (result) => { result.head.subject = { kind: 'node', id: 'n_x', key: 'X-1', title: 'x', layer: 'L1' }; }),
    ['result.head.subject is object; the samples have null']);
  assert.deepEqual(listFaults('files', files, (result) => { result.head.subject = null; }), ['result.head.subject is null; the samples have object']);
  assert.match(listFaults('files', files, (result) => { result.head.subject.id = 'n_other'; })[0], /head.subject.id=n_other is not the rule asked for \(n_rule_api\)/);
  assert.match(listFaults('files', files, (result) => { result.head.subject.layer = 'L9'; })[0], /head.subject.layer=L9 is not a layer/);
  assert.match(listFaults('files', files, (result) => { result.head.subject.key = 'K'.repeat(41); })[0], /head.subject.key has more than 40 characters/);
  assert.deepEqual(listFaults('files', files, (result) => { delete result.head.subject.title; }), ['result.head.subject lacks "title", which every sample has']);
  assert.deepEqual(listFaults('ids', document, (result) => { delete result.head.subject.path; }), ['result.head.subject lacks "path", which every sample has']);
  assert.deepEqual(listFaults('files', files, (result) => { result.head.subject.locator = 'src/a.ts:12'; }), ['result.head.subject.locator is in no sample']);
  assert.match(listFaults('files', 'a page whose texts were cut to stay within the cap', (result) => { result.head.subject.title = 'x'.repeat(49); })[0], /head.subject.title has more than 48 characters/);
  // A page cut to the last step: every text of the page has 16 characters at most, the key of the subject its own 40.
  const narrow = (key) => (result) => {
    const head = (text) => (text === null || [...text].length <= 16 ? text : `${[...text].slice(0, 15).join('')}${values.ellipsis}`);
    result.cut = { chars: 16 };
    Object.assign(result.head.subject, { key, title: head(result.head.subject.title) });
    for (const row of result.rows) {
      row.path = `${values.ellipsis}${[...row.path].slice(-15).join('')}`;
      for (const binding of row.bindings) binding.unit = head(binding.unit);
      row.why.matched = row.why.matched.map(head);
    }
  };
  assert.deepEqual(listFaults('files', 'a page whose texts were cut to stay within the cap', narrow('K'.repeat(40))), [], 'the answer the server gives for a rule with a key of 40 characters');
  assert.deepEqual(listFaults('files', 'a page whose texts were cut to stay within the cap', narrow('K'.repeat(41))), ['head.subject.key has more than 40 characters']);
  assert.match(listFaults('files', 'a page whose texts were cut to stay within the cap', (result) => { narrow('K-1')(result); result.head.subject.title = 'x'.repeat(17); })[0],
    /head.subject.title has more than 16 characters/, 'the title of the subject is cut with the page');
  assert.match(listFaults('ids', document, (result) => { result.head.subject = null; })[0], /head.subject is null; a list of ids.document has a document/);
  assert.match(listFaults('ids', document, (result) => { result.head.subject.id = 'f_other'; })[0], /head.subject.id=f_other is not the file asked for/);
  assert.match(listFaults('ids', document, (result) => { result.head.subject.path = `x/${'y'.repeat(240)}`; })[0], /head.subject.path has more than 240 characters/);
  assert.match(listFaults('ids', 'the Nodes a ChangeSet wrote', (result) => { result.head.subject = { kind: 'document', id: 'f_3b1c9d0e7a2f4c55', path: 'a.md' }; })[0],
    /head.subject is of kind document; a list of ids.change has none/);
});

test('the page reads only what a sample has', () => {
  const reports = [];
  const home = strict('home', full(), (sentence) => reports.push(sentence));
  assert.equal(home.result.matrix.cells.length, 96);
  assert.equal(home.result.launchers[0].key, 'features');
  assert.throws(() => home.result.matrix.cells[0].total, /the page read result.matrix.cells\[\].total of \/api\/home/);
  const list = strict('files', sample('files', 'the files in the scope of a rule'), (sentence) => reports.push(sentence));
  assert.equal(list.result.rows[1].bindings[1].unit, 'useCart');
  assert.throws(() => list.result.rows[0].locator, /the page read result.rows\[\].locator of \/api\/find\?kind=files/);
  assert.equal(reports.length, 2);
});

// Brief rule 5f on the page's side: the number the Overview shows beside an item is the server's count of
// it (`items` of /api/overview, counted by gui_find.overview_items, the rule its list is made by), so the
// page counts no item itself. The cases of the contract name every item, and tests/test_gui_home.py
// holds the server's rule to them; overview-openers.test.mjs holds the number drawn to the server's count.
test('the cases of the Overview items name every item of the figures, each once per case', () => {
  const seen = new Set();
  for (const { name, ids: expected, findings = {} } of itemCases()) {
    const named = [...Object.keys(expected), ...Object.keys(findings)];
    assert.equal(new Set(named).size, named.length, `${name}: an item is named once`);
    for (const item of named) seen.add(item);
  }
  assert.deepEqual([...seen].sort(), values.items.filter((item) => !(item in values.itemArguments)).sort(), 'every item of the figures has a case');
  assert.equal(itemCases().length, 3);
});

test('the numbers of the contract are the caps of the plan', () => {
  assert.equal(values.cells, 96);
  assert.equal(values.rows.length * values.columns.length, 96);
  assert.equal(values.launchers.length, 7);
  assert.deepEqual(values.launchers.map((entry) => entry.key), ['features', 'rules', 'gaps', 'workflows', 'documents', 'changes', 'broken']);
  assert.equal(values.page, 50);
  assert.deepEqual(values.excludedTypes, ['related_to']);
  for (const { opens, ofOpens } of values.launchers) {
    for (const target of [opens, ofOpens]) {
      if (!target) continue;
      if (SOURCE.values.kinds.includes(target.kind)) assert.deepEqual(sourceRequestFaults(FIND, target), [], JSON.stringify(target)); // the lists of P4
      else assert.deepEqual(requestFaults(FIND, target), [], JSON.stringify(target));
    }
  }
});
