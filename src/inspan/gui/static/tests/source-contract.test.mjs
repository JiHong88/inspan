// The contract of stage P4 held to itself: every sample of source-contract.json passes the checks of
// source-contract.mjs and each check faults what it is there for. The real routes are held to the same
// file by tests/test_gui_source.py.
import assert from 'node:assert/strict';
import test from 'node:test';

import { CONTRACT, addressOf, answerFaults, errorSample, idOf, launcherFaults, launcherSample, lensOf, pathOf, requestFaults, routeOf, sample,
  strict } from './source-contract.mjs';

const { values } = CONTRACT;
const FIND = '/api/find';
const GROUP_KEY = { sourceGroup: 'part', docGroup: 'group', batchGroup: 'group', changeGroup: 'group' };
// The request an answer answers (a Focus answer without a ledger names no id: a sample id of the pattern stands in).
function requestOf(route, { result }) {
  if (route === 'search') return { path: '/api/search', params: { q: result.query } };
  if (values.kinds.includes(route)) {
    return { path: FIND, params: { kind: result.kind, ...Object.fromEntries(Object.entries(result.query).filter(([, value]) => value !== null)), offset: result.offset, limit: result.limit } };
  }
  if (GROUP_KEY[route]) {
    const params = { [GROUP_KEY[route]]: result[GROUP_KEY[route]], offset: result.offset, limit: result.limit };
    if (result.document) params.document = result.document.id;
    return { path: pathOf(route, result.id), params };
  }
  if (result === null) return { path: pathOf(route, route === 'doc' ? 'f_0000000000000000' : 'n_some_id'), params: {} };
  return { path: pathOf(route, route === 'fileDoc' ? result.id : result.target.id), params: {} };
}
const faultsOf = (route, name, change) => {
  const answer = sample(route, name);
  change(answer.result, answer);
  return answerFaults(route, answer, requestOf(route, sample(route, name)));
};
const some = (faults, pattern) => assert.ok(faults.some((fault) => pattern.test(fault)), `no fault matches ${pattern}: ${JSON.stringify(faults)}`);
const first = (route) => Object.keys(CONTRACT.routes[route].samples)[0];

test('every sample is an answer the contract allows, and a request for it is one too', () => {
  for (const [route, { samples }] of Object.entries(CONTRACT.routes)) {
    for (const name of Object.keys(samples)) {
      const answer = sample(route, name);
      const request = requestOf(route, answer);
      assert.equal(routeOf(request.path, request.params), route, `${route}: ${name}`);
      assert.deepEqual(requestFaults(request.path, request.params), [], `${route}: ${name}`);
      assert.deepEqual(answerFaults(route, answer, request), [], `${route}: ${name}`);
    }
  }
  for (const [name, { status, body }] of Object.entries(CONTRACT.errors)) {
    assert.ok(status >= 400 && status < 500 && body.error.code && body.error.message, name);
    assert.deepEqual(errorSample(name), { status, body });
  }
  for (const name of Object.keys(CONTRACT.launchers)) assert.deepEqual(launcherFaults(launcherSample(name)), [], name);
  assert.throws(() => sample('source', 'no such sample'), /has no sample/);
  assert.throws(() => errorSample('no such error'), /has no error/);
  assert.throws(() => launcherSample('no such launcher'), /has no launcher/);
});

test('the routes are nine of Focus, four kinds of the lists and the search, all GET; an id is of the pattern of the server', () => {
  assert.deepEqual(Object.keys(CONTRACT.routes), ['source', 'sourceGroup', 'doc', 'docGroup', 'batch', 'batchGroup', 'change', 'changeGroup', 'fileDoc',
    'documents', 'batches', 'questions', 'changes', 'search']);
  assert.equal(routeOf('/api/focus/node/n_dom_order/source'), 'source');
  assert.equal(routeOf('/api/focus/node/n_dom_order/source/group'), 'sourceGroup');
  assert.equal(routeOf('/api/focus/doc/f_0123456789abcdef.2'), 'doc', 'a split file has a dot');
  assert.equal(routeOf('/api/focus/node/f_0123456789abcdef.2/source'), null, 'a Node ID has none');
  assert.equal(routeOf('/api/focus/batch/b_one/group'), 'batchGroup');
  assert.equal(routeOf('/api/focus/change/chg_one/group'), 'changeGroup');
  assert.equal(routeOf('/api/focus/file/a_cart/doc'), 'fileDoc');
  assert.equal(idOf('/api/focus/doc/f_0123456789abcdef/group'), 'f_0123456789abcdef');
  assert.equal(routeOf('/api/focus/batch/b_one', {}, 'POST'), null);
  for (const kind of values.kinds) assert.equal(routeOf(FIND, { kind }), kind);
  for (const kind of ['nodes', 'reach', 'suggested_edges', '', undefined]) {
    assert.equal(routeOf(FIND, { kind }), null, String(kind));
    assert.deepEqual(requestFaults(FIND, { kind }), [`${FIND} kind=${kind} is no route of source-contract.json`]);
  }
  for (const path of ['/api/focus/node/../source', `/api/focus/batch/${'b'.repeat(81)}`, '/api/focus/doc/f_ab%2F..', '/api/focus/change/chg_one/groups']) {
    assert.equal(routeOf(path), null, path);
  }
});

test('a request is held to the arguments and the values of its route', () => {
  some(requestFaults('/api/focus/node/n_one/source/group', {}), /needs "part"/);
  some(requestFaults('/api/focus/node/n_one/source/group', { part: 'all' }), /part=all is not one of own, file, approximate/);
  some(requestFaults('/api/focus/node/n_one/source/group', { part: 'own', document: '../ledger' }), /document=..\/ledger is no document ID/);
  some(requestFaults('/api/focus/doc/f_0123456789abcdef/group', { group: 'L7' }), /group=L7/);
  some(requestFaults('/api/focus/batch/b_one/group', { group: 'nodes', document: 'f_0123456789abcdef' }), /sections only/);
  some(requestFaults('/api/focus/change/chg_one/group', { group: 'node.erase' }), /group=node.erase/);
  assert.deepEqual(requestFaults('/api/focus/change/chg_one/group', { group: 'edge.create' }), []);
  some(requestFaults(FIND, { kind: 'batches', state: 'done' }), /state=done/);
  some(requestFaults(FIND, { kind: 'questions', blocking: 'yes' }), /blocking=yes/);
  some(requestFaults(FIND, { kind: 'documents', every: 'false' }), /every=false/);
  some(requestFaults(FIND, { kind: 'documents', state: 'reflected' }), /does not take "state"/);
  some(requestFaults(FIND, { kind: 'changes', every: 'true', node: 'n_one' }), /not given together/);
  some(requestFaults(FIND, { kind: 'questions', batch: 'b/one' }), /no batch ID/);
  some(requestFaults(FIND, { kind: 'batches', limit: 51 }), /limit=51/);
  some(requestFaults('/api/search', { q: 'x', kind: 'section.2' }), /kind=section.2/);
  some(requestFaults('/api/search', { q: ' ' }), /blank/);
});

test('an answer that leaves the contract is faulted', () => {
  some(faultsOf('source', first('source'), (result) => { result.extra = 1; }), /extra is in no sample/);
  some(faultsOf('source', first('source'), (result) => { result.line.state = 'imported'; }), /line.state=imported/);
  some(faultsOf('doc', first('doc'), (result) => { result.open.total += 1; }), /open.total/);
  some(faultsOf('doc', first('doc'), (result) => { result.nodes.layers[0].line = 'dotted'; }), /line=dotted/);
  some(faultsOf('batch', first('batch'), (result) => { result.target.state = 'done'; }), /target.state=done/);
  some(faultsOf('change', first('change'), (result) => { result.target.executionStatus = 'half'; }), /executionStatus=half/);
  some(faultsOf('change', first('change'), (result) => { result.approval.approvedBy = 'x'.repeat(values.idChars + 1); }), /approvedBy/);
  some(faultsOf('change', first('change'), (result) => { result.operations.groups[0].entity = 'session'; }), /entities and actions/);
  some(faultsOf('documents', first('documents'), (result) => { result.rows[0].why.kind = 'other'; }), /why.kind=other/);
  some(faultsOf('documents', first('documents'), (result) => { result.total = null; }), /unavailable/);
  some(faultsOf('batches', first('batches'), (result) => { result.offset = 7; }), /offset=7/);
  some(faultsOf('source', first('source'), (result) => { result.target.id = 'n_another'; }), /the answer is of n_another/);
  some(faultsOf('doc', first('doc'), (result) => { result.open.rows.push(...Array.from({ length: 200 }, () => result.open.rows[0])); }), /rows; the most is 170|bytes/);
  const wide = sample('questions', first('questions'));
  wide.result.rows = Array.from({ length: 60 }, () => wide.result.rows[0]);
  some(answerFaults('questions', wide), /rows; the most is/);
});

test('the launchers open the new lists, and only the documents launcher can be without numbers', () => {
  for (const name of Object.keys(CONTRACT.launchers)) {
    const entry = launcherSample(name);
    assert.deepEqual([entry.opens, entry.ofOpens], [values.launchers[entry.key].opens, values.launchers[entry.key].ofOpens], name);
  }
  const documents = launcherSample(Object.keys(CONTRACT.launchers).find((name) => name.startsWith('documents')));
  some(launcherFaults({ ...documents, opens: { overview: 'documents' } }), /opens/);
  some(launcherFaults({ ...documents, number: 9, of: 3 }), /number=9 of=3/);
  const changes = launcherSample(Object.keys(CONTRACT.launchers).find((name) => name.startsWith('changes')));
  some(launcherFaults({ ...changes, unknown: 'no_ledger', number: null }), /only the documents launcher/);
});

test('the lens entries and the addresses are the contract’s, and a read of a field no sample has throws', () => {
  assert.equal(lensOf('doc'), 'source');
  assert.equal(lensOf('changes'), 'connections');
  assert.equal(lensOf('elsewhere'), null);
  assert.equal(addressOf('source', 'n_one'), '#focus/node/n_one/source');
  assert.equal(addressOf('doc', 'f_0123456789abcdef'), '#focus/doc/f_0123456789abcdef');
  const reported = [];
  const answer = strict('change', sample('change', first('change')), (sentence) => reported.push(sentence));
  assert.equal(typeof answer.result.target.id, 'string');
  assert.throws(() => answer.result.target.author, /no sample of source-contract.json has that field/);
  assert.equal(reported.length, 1);
});
