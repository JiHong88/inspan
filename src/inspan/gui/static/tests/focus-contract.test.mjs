// The Focus contract held to itself: every sample of focus-contract.json passes the checks of
// focus-contract.mjs, each check faults what it is there for, and the folder-group cases hold every
// file once. The real routes are held to the same file by tests/test_gui_focus.py.
import assert from 'node:assert/strict';
import test from 'node:test';

import { CONTRACT, answerFaults, byCodePoint, errorSample, folderCases, idOf, requestFaults, routeOf, sample, strict } from './focus-contract.mjs';
import { FULL_ID, SUGGESTED, bindings, model, server } from './focus-standin.mjs';

const NODE = '/api/focus/node/n_ux_outbound';
const GROUP = `${NODE}/group`;
const whole = () => sample('node', 'a Node with neighbours on both sides and code');
const faultsOf = (name, change, request) => {
  const answer = name === 'node' ? whole() : sample('group', name);
  change(answer.result, answer);
  return answerFaults(name === 'node' ? 'node' : 'group', answer, request);
};

test('every sample is an answer the contract allows, and a request for it is one too', () => {
  for (const [route, { samples }] of Object.entries(CONTRACT.routes)) {
    for (const name of Object.keys(samples)) assert.deepEqual(answerFaults(route, sample(route, name)), [], `${route}: ${name}`);
  }
  for (const name of Object.keys(CONTRACT.routes.group.samples)) {
    const { result } = sample('group', name);
    const request = { path: `/api/focus/node/${result.id}/group`, params: { side: result.side, group: result.group } };
    assert.deepEqual(requestFaults(request.path, request.params), [], name);
    assert.deepEqual(answerFaults('group', sample('group', name), request), [], name);
  }
  for (const [name, { status, body }] of Object.entries(CONTRACT.errors)) {
    assert.ok(status >= 400 && status < 500 && body.error.code && body.error.message, name);
    assert.deepEqual(errorSample(name), { status, body });
  }
  assert.throws(() => sample('node', 'no such sample'), /has no sample/);
  assert.throws(() => errorSample('no such error'), /has no error/);
});

test('the two routes are the only ones, both GET, and an id is of the pattern of the server', () => {
  assert.equal(routeOf(NODE), 'node');
  assert.equal(routeOf(GROUP), 'group');
  assert.equal(idOf(GROUP), 'n_ux_outbound');
  assert.equal(routeOf(NODE, 'POST'), null);
  for (const path of ['/api/focus', '/api/focus/node/', '/api/focus/node/ab', `/api/focus/node/${'a'.repeat(81)}`, '/api/focus/node/a/b', '/api/focus/node/a.b',
    `${GROUP}/rows`, '/api/focus/rule/n_ux_outbound']) {
    assert.equal(routeOf(path), null, path);
    assert.deepEqual(requestFaults(path), [`${path} is no route of focus-contract.json`]);
  }
  assert.deepEqual(requestFaults(NODE, {}, { method: 'POST' }), [`POST ${NODE} is no route of focus-contract.json`]);
});

test('a request is faulted for an argument the route does not take, a missing one and a value outside the lists', () => {
  assert.deepEqual(requestFaults(NODE), []);
  assert.deepEqual(requestFaults(NODE, { lens: 'origin' }), [`${NODE} does not take "lens"`]);
  assert.deepEqual(requestFaults(GROUP, { side: 'up', group: 'related_to', offset: 50, limit: 50 }), []);
  assert.deepEqual(requestFaults(GROUP, { side: 'down', group: 'consumes', limit: 1 }), []);
  assert.deepEqual(requestFaults(GROUP), [`${GROUP} needs "side"`, `${GROUP} needs "group"`]);
  assert.deepEqual(requestFaults(GROUP, { side: 'left', group: 'L1' }), ['side=left is not one of up, down']);
  assert.deepEqual(requestFaults(GROUP, { side: 'up', group: 'implements' }), ['group=implements is not one of L0, L1, L2, L3, L4, L5, L6, related_to']);
  assert.deepEqual(requestFaults(GROUP, { side: 'down', group: 'related_to' }).length, 1, 'related_to is a group of side up only');
  for (const limit of [0, 51, -1, 1.5, '50']) assert.deepEqual(requestFaults(GROUP, { side: 'up', group: 'L1', limit }), [`limit=${limit} is not 1..50`]);
  for (const offset of [-1, 0.5, '0']) assert.deepEqual(requestFaults(GROUP, { side: 'up', group: 'L1', offset }), [`offset=${offset} is not a count`]);
  assert.deepEqual(requestFaults(GROUP, { side: 'up', group: 'L1', kind: 'nodes' }), [`${GROUP} does not take "kind"`]);
});

test('an answer is faulted for a field, a type or a null that no sample shows', () => {
  assert.deepEqual(faultsOf('node', (result) => { result.reach = []; }), ['result.reach is in no sample']);
  assert.deepEqual(faultsOf('node', (result) => { delete result.left; }), ['result lacks "left", which every sample has']);
  assert.deepEqual(faultsOf('node', (result) => { result.target.title = null; }), ['result.target.title is null; the samples have string']);
  assert.deepEqual(faultsOf('node', (result) => { result.up[0].rows[0].edgeId = 'e_one'; }), ['result.up[].rows[].edgeId is in no sample'],
    'a row of the first answer has no Edge id');
  assert.deepEqual(faultsOf('node', (result) => { result.verdict.bindings.consumes = { confirmed: 0, suggested: 0 }; }), ['result.verdict.bindings.consumes is in no sample']);
  assert.deepEqual(faultsOf('node', (result) => { result.up[0].types = ['depends_on']; }), ['result.up[].types is array; the samples have object']);
  assert.deepEqual(faultsOf('the rows of a layer group', (result) => { delete result.rows[0].edgeId; }), ['result.rows[] lacks "edgeId", which every sample has']);
  assert.deepEqual(faultsOf('the bindings of a code group', (result) => { result.files[0].line = 12; }), ['result.files[].line is in no sample'],
    'code is named by path and unit only');
});

test('the first answer is faulted for a group, a count, a line or a row that is not what the contract says', () => {
  const said = (change) => faultsOf('node', change).join('\n');
  assert.match(said((result) => { result.up.reverse(); }), /the groups of up are related_to, L2, L1/);
  assert.match(said((result) => { result.up[0].key = 'implements'; }), /up\[0\] \(implements\) is of kind nodes; its key says files/);
  assert.match(said((result) => { result.down.push(result.down[0]); }), /the groups of down are/);
  assert.match(said((result) => { result.down[0].total = 8; }), /down\[0\]\.total is not confirmed \+ suggested/);
  assert.match(said((result) => { result.up[2].line = 'solid'; }), /up\[2\]\.line=solid does not say whether a row is confirmed/);
  assert.match(said((result) => { result.down[0].types.depends_on = 5; }), /down\[0\]\.types sum to 6, not to total 7/);
  assert.match(said((result) => { result.down[0].types = { blocks: 7 }; }), /down\[0\]\.types\.blocks=7 is not a count of an Edge type/);
  assert.match(said((result) => { result.down[0].review = 0; }), /down\[0\]\.review is not the number of suggested Edges/);
  assert.match(said((result) => { result.down[0].rows.pop(); }), /down\[0\] has 5 rows; it should have 6/);
  assert.match(said((result) => { result.up[0].rows.reverse(); }), /up\[0\]\.rows\[1\] is before up\[0\]\.rows\[0\]/, 'confirmed rows come first');
  assert.match(said((result) => { result.up[2].rows.reverse(); }), /up\[2\]\.rows\[1\] is before/, 'then the key decides');
  assert.match(said((result) => { result.up[0].rows[0].layer = 'L2'; }), /up\[0\]\.rows\[0\] \(L2, depends_on\) is not a row of group L1/);
  assert.match(said((result) => { result.up[0].rows[0].type = 'related_to'; }), /is not a row of group L1/);
  assert.match(said((result) => { result.up[0].rows[0].status = 'rejected'; }), /status=rejected is not one of confirmed, suggested/);
  assert.match(said((result) => { result.down[2].folders.pop(); }), /down\[2\]\.folders hold 7 files, not the group's 8/, 'the folder rows hold every file');
  assert.match(said((result) => { result.down[2].files = 10; }), /down\[2\]\.files=10 is not 1\.\.total/);
  assert.match(said((result) => { delete result.down[2].folders; result.down[2].rows = []; }), /down\[2\] of kind files lacks "folders"/);
  assert.match(said((result) => { result.review.address = '#review'; }), /review\.address=#review is not the Review address of the Node/);
  assert.match(said((result) => { result.review.suggested = 5; }), /review\.suggested=5 is not the sum of the groups' review \(6\)/);
  assert.match(said((result) => { result.verdict.bindings.implements.confirmed = 8; }), /verdict\.bindings\.implements\.confirmed is not the count of the group implements/);
  assert.match(said((result) => { result.verdict.missing = ['verifies']; }), /verdict\.missing has "verifies", which verdict\.expects does not expect/);
  assert.match(said((result) => { result.verdict.isolated = true; }), /verdict\.isolated is true of a Node that has rows/);
  assert.match(said((result) => { result.target.lifecycle = 'done'; }), /target\.lifecycle=done/);
  assert.match(said((result) => { result.target.key = `UX-${'0'.repeat(40)}`; }), /target\.key has more than 40 characters/);
  assert.deepEqual(answerFaults('node', whole(), { path: '/api/focus/node/n_other_node' }), ['the answer is of n_ux_outbound, the request of n_other_node']);
});

test('a cut says how many rows and characters the answer keeps, and the answer keeps to it and to the cap', () => {
  const said = (change) => faultsOf('node', change).join('\n');
  for (const cut of [{ rows: 6, chars: null }, { rows: 7, chars: null }, { rows: 4, chars: 21 }, { rows: 0, chars: 16 }, { rows: -1, chars: null }]) {
    assert.match(said((result) => { result.cut = cut; }), /is not a step of the contract/, JSON.stringify(cut));
  }
  assert.match(said((result) => { result.cut = { rows: 3, chars: null }; }), /down\[0\] has 6 rows; it should have 3/);
  assert.match(said((result) => { result.cut = { rows: 6, chars: 16 }; }), /down\[2\] has a path of more than 16 characters/);
  assert.match(said((result) => { result.cut = { rows: 6, chars: 16 }; result.down[0].rows[2].title = 'Allocation policy'; }), /down\[0\] has a title of more than 16 characters/);
  const cut = sample('node', 'an answer that was cut to stay within the cap').result;
  assert.deepEqual(cut.cut, { rows: 4, chars: 20 });
  assert.ok(cut.down[0].rows.every((row) => [...row.title].length <= 20) && cut.down[0].rows[0].title.endsWith(CONTRACT.values.ellipsis), 'a cut title ends with the mark');
  assert.ok(cut.down[1].folders.every((row) => [...row.path].length === 20 && row.path.startsWith(CONTRACT.values.ellipsis)), 'a cut path starts with it');
  const none = sample('node', 'an answer that kept every text and gave up rows').result;
  assert.deepEqual([none.cut, none.down[0].rows, none.down[0].total], [{ rows: 0, chars: null }, [], 80], 'a group keeps its numbers without its rows');
  assert.match(said((result) => { result.target.title = '가'.repeat(6000); }), /the answer has \d+ bytes; the most is 16384/);
});

test('an answer of the group route is faulted for rows that are not a page of the group that was asked', () => {
  const rows = 'the rows of a layer group';
  const files = 'the bindings of a code group';
  const asked = { path: GROUP, params: { side: 'down', group: 'L4' } };
  assert.deepEqual(faultsOf(rows, (result) => { result.group = 'related_to'; }), ['down/related_to is not a group of the contract']);
  assert.deepEqual(faultsOf(rows, (result) => { result.kind = 'files'; }), ['group L4 is of kind files; its key says nodes']);
  assert.deepEqual(faultsOf('a code group the Node has nothing in', (result) => { result.rows = []; delete result.files; }), ['an answer of kind files has "files" and not "rows"']);
  assert.deepEqual(faultsOf(rows, (result) => { result.rows.pop(); }), ['6 rows from 0 of 7 with limit 50: it should be 7']);
  assert.deepEqual(faultsOf(rows, (result) => { result.offset = 5; result.rows.splice(0, 5); }), [], 'a later page');
  assert.deepEqual(faultsOf(rows, (result) => { result.limit = 51; }), ['limit=51 is not 1..50']);
  assert.deepEqual(faultsOf(rows, (result) => { result.rows.reverse(); }).length, 6, 'the order of the first answer');
  assert.deepEqual(faultsOf(files, (result) => { result.files[0].relation = 'verifies'; }), ['files[0].relation=verifies is not the group implements']);
  assert.deepEqual(faultsOf(files, (result) => { result.files[0].condition = 'gone'; }), ['files[0].condition=gone is not one of dead, stale']);
  assert.deepEqual(faultsOf(files, (result) => { [result.files[0], result.files[1]] = [result.files[1], result.files[0]]; }), ['files[1] is before files[0] in the order of the contract']);
  // A binding is one (Node, relation, unit, nodePath) of its file: rows of one file and one unit differ in nodePath alone.
  const parts = 'the bindings of a file bound to two parts of the Node';
  const twins = sample('group', parts).result.files;
  assert.deepEqual(twins.map((row) => row.nodePath).slice(0, 3), [null, '/content/endpoints/0', '/content/endpoints/1']);
  assert.equal(new Set(twins.map(({ nodePath, ...row }) => JSON.stringify(row))).size, 1, 'nothing else of the rows differs');
  assert.deepEqual(faultsOf(parts, (result) => { delete result.files[0].nodePath; }), ['result.files[] lacks "nodePath", which every sample has']);
  assert.deepEqual(faultsOf(parts, (result) => { [result.files[0], result.files[1]] = [result.files[1], result.files[0]]; }), ['files[1] is before files[0] in the order of the contract'],
    'a binding of the whole Node comes first');
  assert.deepEqual(faultsOf(parts, (result) => { [result.files[1], result.files[2]] = [result.files[2], result.files[1]]; }), ['files[2] is before files[1] in the order of the contract'],
    'then the nodePath decides');
  // A nodePath longer than the contract allows was cut: it keeps its end, starts with the mark and says nothing of the order.
  const { nodePathChars, ellipsis } = CONTRACT.values;
  assert.ok([...twins[3].nodePath].length === nodePathChars && twins[3].nodePath.startsWith(ellipsis) && twins[3].nodePath.endsWith('/description'));
  assert.deepEqual(faultsOf(parts, (result) => { result.files.splice(1, 0, result.files.pop()); }), [], 'wherever the cut one stands: the server orders by the whole nodePath');
  assert.deepEqual(faultsOf(parts, (result) => { result.files[2].nodePath = `/content/${'x'.repeat(nodePathChars)}`; }), [`files[2].nodePath has more than ${nodePathChars} characters`]);
  assert.deepEqual(faultsOf(parts, (result) => { result.files[2].nodePath = `/content/${'가'.repeat(nodePathChars - 9)}`; }), [], 'characters are counted, not bytes');
  assert.deepEqual(faultsOf(parts, (result) => { result.files[2].nodePath = 'content/endpoints/1'; }),
    ['files[2].nodePath=content/endpoints/1 is neither a pointer into the Node nor the end of one that was cut']);
  assert.deepEqual(faultsOf(parts, (result) => { result.files[2].nodePath = `${ellipsis}/endpoints/1`; }),
    [`files[2].nodePath=${ellipsis}/endpoints/1 is neither a pointer into the Node nor the end of one that was cut`], 'a cut one has all the characters the contract allows');
  assert.deepEqual(faultsOf(rows, () => {}, asked), []);
  assert.deepEqual(faultsOf(rows, () => {}, { path: GROUP, params: { side: 'down', group: 'L4', limit: 6 } }), ['the answer has limit=50, the request limit=6']);
  assert.deepEqual(faultsOf(rows, () => {}, { path: '/api/focus/node/n_other_node/group', params: asked.params }), ['the answer has id=n_ux_outbound, the request id=n_other_node']);
  assert.deepEqual(faultsOf(rows, () => {}, { path: GROUP, params: { side: 'up', group: 'L4', offset: 50 } }),
    ['the answer has side=down, the request side=up', 'the answer has offset=0, the request offset=50']);
});

test('a page of the group route keeps to its byte cap, and a cut page says to which step its texts were cut and keeps to it', () => {
  const { listBytes, cutChars, ellipsis } = CONTRACT.values;
  const cutRows = 'the rows of a layer group, their texts cut to fit';
  const files = 'the bindings of a code group';
  const sampled = sample('group', cutRows).result;
  assert.equal(sampled.cut.chars, cutChars.at(-1));
  assert.ok(sampled.rows.every((row) => [...row.title].length === sampled.cut.chars && row.title.endsWith(ellipsis)), 'a cut title ends with the mark');
  assert.deepEqual(faultsOf(cutRows, (result) => { result.cut = { chars: 17 }; }), ['cut={"chars":17} is not a step of the contract']);
  for (const cut of [{ chars: null }, { rows: 6, chars: 16 }, {}]) assert.ok(faultsOf(cutRows, (result) => { result.cut = cut; }).length, JSON.stringify(cut));
  assert.deepEqual(faultsOf(cutRows, (result) => { result.rows[0].title = 'Pick the allocated lines'; }), ['rows[0].title has more than 16 characters']);
  assert.deepEqual(faultsOf(files, (result) => { result.cut = { chars: 16 }; }).filter((fault) => /more than/.test(fault)), [
    ...Array.from({ length: 9 }, (_, index) => `files[${index}].path has more than 16 characters`), 'files[0].unit has more than 16 characters'].sort((a, b) => a.localeCompare(b, 'en', { numeric: true })));
  // Rows cut to the step do not say their order: the server orders by the whole texts.
  assert.deepEqual(faultsOf(files, (result) => {
    result.cut = { chars: 48 };
    [result.files[0], result.files[1]] = [result.files[1], result.files[0]];
  }).filter((fault) => /before/.test(fault)), []);
  assert.match(faultsOf('the rows of a layer group', (result) => { result.rows[0].title = '가'.repeat(30000); }).join('\n'), new RegExp(`the page has \\d+ bytes; the most is ${listBytes}`));
});

test('the stand-in server gives the nodePath of every file row and takes a file bound to two parts of a Node', async () => {
  // The rows the stand-in makes are bindings of the whole Node; a test of the page that needs more gives a sample as a page.
  assert.ok(bindings('implements', 'src/app', 2, 3, 2).every((row) => row.nodePath === null));
  const nodes = model();
  const parts = sample('group', 'the bindings of a file bound to two parts of the Node');
  nodes.get(parts.result.id).pages['down/consumes'] = parts.result.files;
  const srv = server(nodes);
  const twins = await srv.request(`/api/focus/node/${parts.result.id}/group`, { params: { side: 'down', group: 'consumes' } });
  assert.deepEqual(twins.result.files.map((row) => row.nodePath), parts.result.files.map((row) => row.nodePath));
  assert.equal(new Set(twins.result.files.map((row) => `${row.id} ${row.unit} ${row.nodePath}`)).size, 4, 'no two rows read the same');
  const made = await srv.request(`/api/focus/node/${FULL_ID}/group`, { params: { side: 'down', group: 'follows' } });
  assert.equal(made.result.files.length, CONTRACT.values.page);
  assert.ok(made.result.files.every((row) => row.nodePath === null));
  // The rows it makes from the folder rows of a sample of the first answer are bindings of the whole Node as well.
  const code = SUGGESTED.result.down.find((group) => group.kind === 'files');
  const ofSample = await srv.request(`/api/focus/node/${SUGGESTED.result.target.id}/group`, { params: { side: 'down', group: code.key } });
  assert.ok(ofSample.result.files.length > 0 && ofSample.result.files.every((row) => row.nodePath === null));
  assert.deepEqual(srv.faults, []);
});

test('the page cannot read a field that no sample has', () => {
  const faults = [];
  const answer = strict('node', whole(), (fault) => faults.push(fault));
  assert.equal(answer.result.up[0].rows[0].key, 'BIZ-001');
  assert.equal(answer.result.down[2].folders[0].files, 2);
  assert.equal(answer.result.up[0].types.depends_on, 2);
  assert.equal(answer.result.up[0].types.verifies, undefined, 'the fields of `types` are Edge types: a type the group does not have is not there');
  assert.equal(answer.result.down[0].folders, undefined, 'side down has both kinds of group: a field of the other kind can be asked for');
  assert.throws(() => answer.result.up[0].folders, /result\.up\[\]\.folders/, 'side up has groups of Nodes only');
  assert.throws(() => answer.result.up[0].rows[0].edgeId, /the page read result\.up\[\]\.rows\[\]\.edgeId of \/api\/focus\/node\/\{id\}: no sample of focus-contract\.json has that field/);
  assert.throws(() => answer.result.reach, /result\.reach/);
  assert.equal(faults.length, 3);
  const page = strict('group', sample('group', 'the bindings of a code group'));
  assert.equal(page.result.files[0].unit, 'createOutboundOrder');
  assert.throws(() => page.result.files[0].locator, /result\.files\[\]\.locator/);
});

test('the lists of the contract agree with each other', () => {
  const { values } = CONTRACT;
  assert.deepEqual(values.groups.up, [...values.layers, 'related_to']);
  assert.deepEqual(values.groups.down, [...values.layers, ...values.codeRelations]);
  assert.equal(values.groups.up.length + values.groups.down.length, values.groupsMax, 'the most groups an answer can have');
  assert.ok(values.verdictRelations.every((relation) => values.codeRelations.includes(relation)));
  assert.ok(values.expectations.every((relation) => values.verdictRelations.includes(relation)));
  assert.deepEqual([...values.cutChars].sort((a, b) => b - a), values.cutChars, 'the longest texts are tried first');
  assert.equal(values.folderMax.focus, values.rows);
  assert.deepEqual(['a', 'ａ', '😀', '𝒜', 'B', ''].sort(byCodePoint), ['', 'B', 'a', 'ａ', '𝒜', '😀'], 'code point order, where UTF-16 would put 𝒜 and 😀 before ａ');
});

test('every folder-group case holds each file once, within its number of rows and in the order of the contract', () => {
  const cases = folderCases();
  assert.ok(cases.length >= 20);
  assert.equal(new Set(cases.map((entry) => entry.name)).size, cases.length, 'a case has its own name');
  for (const { name, max, items, groups } of cases) {
    assert.ok(Array.isArray(items) && groups.length <= max, name);
    const paths = new Set(items.map((item) => item.path));
    const sum = (field) => groups.reduce((total, row) => total + row[field], 0);
    assert.deepEqual([sum('files'), sum('confirmed'), sum('suggested')],
      [paths.size, items.filter((item) => item.status === 'confirmed').length, items.filter((item) => item.status === 'suggested').length], name);
    // A row of one file is that file; a folder row holds the files below its path; a rest row what is
    // left of its folder beside the rows below it.
    const own = groups.filter((row) => !row.rest);
    const within = (row, path) => (row.files === 1 && !row.rest ? path === row.path : row.path === '' || path.startsWith(`${row.path}/`));
    for (const row of own) {
      const held = [...paths].filter((path) => within(row, path));
      assert.equal(held.length, row.files, `${name}: ${row.path}`);
      assert.equal(items.filter((item) => within(row, item.path) && item.status === 'confirmed').length, row.confirmed, `${name}: ${row.path}`);
      if (row.files === 1) assert.ok(paths.has(row.path), `${name}: a row of one file is the file`);
    }
    for (const row of groups.filter((entry) => entry.rest)) {
      const held = [...paths].filter((path) => within(row, path) && !own.some((other) => within(other, path) && within(row, other.path)));
      assert.equal(held.length, row.files, `${name}: the rest of ${row.path || 'the application folder'}`);
      assert.ok(row.files >= 2, name);
    }
    const order = [...groups].sort((a, b) => a.rest - b.rest || (a.rest ? 0 : b.files - a.files) || byCodePoint(a.path, b.path));
    assert.deepEqual(groups, order, name);
  }
});
