// The contract of stage P3 held to itself: every sample of lens-contract.json passes the checks of
// lens-contract.mjs and each check faults what it is there for. The real routes are held to the same
// file by tests/test_gui_lens.py.
import assert from 'node:assert/strict';
import test from 'node:test';

import { CONTRACT, answerFaults, errorSample, idOf, launcherFaults, launcherSample, reachArgument, reachArgumentFaults, requestFaults, routeOf, sample,
  strict } from './lens-contract.mjs';

const { values } = CONTRACT;
const FIND = '/api/find';
const LADDER = '/api/focus/node/n_dom_order/reach';
const pathOf = (route, id) => CONTRACT.routes[route].path.replace('{id}', id);
// The request an answer answers.
function requestOf(route, { result }) {
  if (route === 'ladder') return { path: pathOf(route, result.target.id), params: { dir: result.dir } };
  if (route === 'rule' || route === 'file') return { path: pathOf(route, result.target.id), params: {} };
  if (route === 'fileGroup') return { path: pathOf(route, result.id), params: { group: result.group, offset: result.offset, limit: result.limit } };
  return { path: FIND, params: { kind: result.kind, ...Object.fromEntries(Object.entries(result.query).filter(([, value]) => value !== null)), offset: result.offset, limit: result.limit } };
}
const faultsOf = (route, name, change) => {
  const answer = sample(route, name);
  change(answer.result, answer);
  return answerFaults(route, answer, requestOf(route, sample(route, name)));
};
const some = (faults, pattern) => assert.ok(faults.some((fault) => pattern.test(fault)), `no fault matches ${pattern}: ${JSON.stringify(faults)}`);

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
  assert.throws(() => sample('ladder', 'no such sample'), /has no sample/);
  assert.throws(() => sample('lens', 'no such route'), /has no sample/);
  assert.throws(() => errorSample('no such error'), /has no error/);
  assert.throws(() => launcherSample('no such launcher'), /has no launcher/);
});

test('the routes are four of Focus and two kinds of the lists, all GET, and an id is of the pattern of the server', () => {
  assert.deepEqual(Object.keys(CONTRACT.routes), ['ladder', 'rule', 'file', 'fileGroup', 'reach', 'workflows']);
  assert.equal(routeOf(LADDER), 'ladder');
  assert.equal(routeOf('/api/focus/rule/n_rule_api'), 'rule');
  assert.equal(routeOf('/api/focus/file/a_cart_api'), 'file');
  assert.equal(routeOf('/api/focus/file/a_cart_api/group'), 'fileGroup');
  assert.equal(idOf('/api/focus/file/a_cart_api/group'), 'a_cart_api');
  assert.equal(idOf(LADDER), 'n_dom_order');
  for (const kind of values.kinds) assert.equal(routeOf(FIND, { kind }), kind);
  for (const kind of ['nodes', 'files', 'suggested_edges', 'lenses', '', undefined]) {
    assert.equal(routeOf(FIND, { kind }), null, String(kind));
    assert.deepEqual(requestFaults(FIND, { kind }), [`${FIND} kind=${kind} is no route of lens-contract.json`]);
  }
  assert.equal(routeOf(LADDER, {}, 'POST'), null);
  assert.deepEqual(requestFaults(LADDER, { dir: 'down' }, { method: 'POST' }), [`POST ${LADDER} is no route of lens-contract.json`]);
  for (const path of ['/api/focus/node/n_dom_order', '/api/focus/node/n_dom_order/group', '/api/focus/rule/n_x/reach', '/api/focus/file/../x', `/api/focus/file/${'a'.repeat(81)}`,
    '/api/focus/doc/d_abc', '/api/focus/node/n%2Fx/reach', '/api/focus/rule/']) {
    assert.equal(routeOf(path), null, path);
    assert.equal(idOf(path), null, path);
  }
});

test('a request is held to the arguments of its route and to the lists of the contract', () => {
  assert.deepEqual(requestFaults(LADDER, {}), ['ladder needs "dir"']);
  assert.deepEqual(requestFaults(LADDER, { dir: 'sideways' }), ['dir=sideways is not one of down, up']);
  assert.deepEqual(requestFaults(LADDER, { dir: 'up', layer: 'L3' }), ['ladder does not take "layer"']);
  assert.deepEqual(requestFaults('/api/focus/rule/n_rule_api', { dir: 'up' }), ['rule does not take "dir"']);
  assert.deepEqual(requestFaults('/api/focus/file/a_cart_api/group', {}), ['fileGroup needs "group"']);
  assert.deepEqual(requestFaults('/api/focus/file/a_cart_api/group', { group: 'implements' }), [`group=implements is not one of ${values.fileGroups.join(', ')}`]);
  assert.deepEqual(requestFaults('/api/focus/file/a_cart_api/group', { group: 'units', limit: 51, offset: -1 }), ['limit=51 is not 1..50', 'offset=-1 is not a count']);
  assert.deepEqual(requestFaults(FIND, { kind: 'reach' }), ['reach needs "node"', 'reach needs "dir"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'reach', node: 'n/../x', dir: 'left', layer: 'L7', mark: 'none' }),
    ['dir=left is not one of down, up', 'layer=L7 is not one of L0, L1, L2, L3, L4, L5, L6', 'mark=none is not one of confirmed, suggested, files, breaks', 'node=n/../x is no Node ID']);
  assert.deepEqual(requestFaults(FIND, { kind: 'reach', node: 'n_dom_order', dir: 'down', row: 'L1' }), ['reach does not take "row"']);
  assert.deepEqual(requestFaults(FIND, { kind: 'workflows', breaks: 'most' }), ['breaks=most is not one of some, none']);
  assert.deepEqual(requestFaults(FIND, { kind: 'workflows', breaks: 'some', limit: 50, offset: 0 }), []);
  assert.deepEqual(requestFaults(FIND, { kind: 'workflows', node: 'n_dom_order' }), ['workflows does not take "node"']);
});

test('the argument reach of the review queue is three parts in one form and is given alone', () => {
  const value = reachArgument('down', 'n_dom_order', 'n_ux_cart');
  assert.equal(value, 'down.n_dom_order.n_ux_cart');
  assert.deepEqual(reachArgumentFaults({ kind: 'suggested_edges', reach: value }), []);
  assert.deepEqual(reachArgumentFaults({ kind: 'suggested_edges', reach: value, view: 'deferred', limit: 50 }), []);
  for (const bad of ['', 'n_dom_order', 'down.n_dom_order', 'sideways.n_dom_order.n_ux_cart', 'down.n_dom_order.n_ux_cart.more', 'down.n/x.n_ux_cart', `up.${'n'.repeat(81)}.n_ux_cart`, undefined]) {
    assert.deepEqual(reachArgumentFaults({ reach: bad }), [`reach=${bad} is not {dir}.{target}.{node}`], String(bad));
  }
  assert.deepEqual(reachArgumentFaults({ reach: value, pair: 'L3-L1', node: 'n_ux_cart' }), ['reach is given alone: not with "pair"', 'reach is given alone: not with "node"']);
  const entry = sample('ladder', 'a workflow whose reach breaks').result.breaks.rows[0].why.review;
  assert.equal(entry.address, values.addresses.review.replace('{dir}', 'down').replace('{target}', 'n_dom_order').replace('{id}', 'n_ux_cart'));
});

test('a ladder is seven steps whose sums are its totals, and its breaks are the first of their list', () => {
  const ladder = (change) => faultsOf('ladder', 'a workflow whose reach breaks', change);
  some(ladder((result) => { result.steps.pop(); }), /not the 7 layers in order/);
  some(ladder((result) => { result.steps[3].confirmed += 1; }), /total\.confirmed=4 is not the sum of the steps \(5\)/);
  some(ladder((result) => { result.total.files = 12; }), /total\.files=12 is not between/);
  some(ladder((result) => { result.total.files = 4; }), /total\.files=4 is not between/);
  some(ladder((result) => { result.breaks.total = 9; }), /9 breaks among 5 Nodes reached/);
  some(ladder((result) => { result.breaks.rows.pop(); }), /2 break rows of 3: it should be 3/);
  some(ladder((result) => { result.breaks.rows.reverse(); }), /is before breaks\.rows\[\d\] in the order/);
  some(ladder((result) => { result.breaks.rows[1].why.missing = ['verifies']; }), /is not what the Node lacks/);
  some(ladder((result) => { result.breaks.rows[2].why.suggestedBindings = 1; result.breaks.rows[2].why.missing = ['verifies']; result.breaks.rows[2].marks.missing = ['verifies']; }), /only a suggested implements binding can close a break/);
  some(ladder((result) => { result.breaks.rows[0].why.review.suggested = 0; }), /suggested >= 1/);
  some(ladder((result) => { result.breaks.rows[0].why.review.address = '#review/node/n_ux_cart'; }), /is not \{#review\/reach\/down\/n_dom_order\/n_ux_cart/);
  some(ladder((result) => { result.breaks.rows[0].why.review = null; }), /reached through a suggested Edge and has no review entry/);
  some(ladder((result) => { result.breaks.rows[1].why.review = { address: '#review/reach/down/n_dom_order/n_ux_checkout', suggested: 1 }; }), /its path has no suggested Edge to review/);
  some(ladder((result) => { result.dir = 'up'; }), /the answer has dir=up, the request dir=down/);
  some(ladder((result) => { result.target.id = 'n_dom_return'; }), /the answer is of n_dom_return/);
  some(ladder((result) => { result.cut = { chars: 5 }; }), /cut=\{"chars":5\} is not a step/);
  some(ladder((result) => { result.cut = { chars: 16 }; result.breaks.rows[0].title = 'x'.repeat(17); }), /title has more than 16 characters/);
  some(ladder((result) => { result.cli = 'inspan impact'; }), /cli is in no sample/);
  some(faultsOf('ladder', 'a feature read upward', (result) => { result.breaks.rows[0].layer = 'L0'; }), /in the upward reach L0 is never a break/);
  some(ladder((result) => { result.breaks.rows[0].title = 'x'.repeat(17000); }), /bytes; the most is 16384/);
});

test('rule Focus is the coverage of Core, with rows of the lists it opens', () => {
  const rule = (change, name = 'a rule with a file that deviates') => faultsOf('rule', name, change);
  some(rule((result) => { result.coverage.judged += 1; }), /coverage does not add up/);
  some(rule((result) => { result.deviates.total = 2; }), /deviates\.total=2 is not coverage\.deviates \(1\)/);
  some(rule((result) => { result.unjudged.total = 6; }), /unjudged\.total=6 is not coverage\.unjudged/);
  some(rule((result) => { result.deviates.rows = []; }), /deviates carries 0 rows of 1; it should carry 1/);
  some(rule((result) => { result.deviates.rows[0].judgement = 'mixed'; }), /judgement=mixed/);
  some(rule((result) => { result.unjudged.folders[0].files = 4; }), /do not hold every unjudged file once/);
  some(rule((result) => { result.status = 'unscoped'; }), /has no file in its scope/);
  some(rule((result) => { result.status = 'governing'; }), /status=governing is not one of/);
  some(rule((result) => { result.patterns.total = 30; }), /patterns carries 2 rows of 30; it should carry 20/);
  some(rule((result) => { result.cut = { rows: 5, chars: 16 }; }), /is not of the steps of the contract/);
  some(rule((result) => { result.target.id = 'n_other'; }), /the answer is of n_other/);
  some(rule((result) => { result.issues.total = 1; }, 'a Node that is not a rule'), /declares no appliesTo has no glob and no issue/);
  assert.deepEqual(Object.keys(values.coverageOpens), ['inScope', 'follows', 'deviates', 'mixed', 'linked', 'unjudged', 'boundOutsideScope']);
});

test('file Focus groups bindings by layer and carries the rules of the path', () => {
  const file = (change, name = 'a file with units, Nodes of two layers and two rules') => faultsOf('file', name, change);
  some(file((result) => { result.groups.reverse(); }), /not layers in order, each once/);
  some(file((result) => { result.groups[0].confirmed = 3; }), /confirmed and suggested do not add up/);
  some(file((result) => { result.groups[0].relations.implements = 5; }), /relations do not add up/);
  some(file((result) => { result.groups[0].line = 'dotted'; }), /line=dotted with 2 confirmed/);
  some(file((result) => { result.groups[0].rows.pop(); }), /carries 2 rows of 3/);
  some(file((result) => { result.groups[0].rows[0].layer = 'L3'; }), /layer=L3 in group L4/);
  some(file((result) => { result.groups[0].rows[0].relation = 'depends_on'; }), /relation=depends_on is not one of/);
  some(file((result) => { result.rules.total = 3; }), /rules\.total=3 is not summary\.rules \(2\)/);
  some(file((result) => { result.rules.rows[1].bindings = []; result.rules.rows[1].bindingTotal = 0; }), /neither in the scope of the rule nor bound to it/);
  some(file((result) => { result.rules.rows[0].judgement = 'unjudged'; }), /judgement=unjudged with 1 bindings/);
  some(file((result) => { result.field = null; }), /cli and field are null together/);
  some(file((result) => { result.units.rows.pop(); }), /units carries 1 names of 2/);
  some(file((result) => { result.target.locator = 'L10'; }), /target\.locator is in no sample/);
  const group = (change, name = 'the bindings of one layer') => faultsOf('fileGroup', name, change);
  some(group((result) => { result.rows.pop(); }), /2 rows from 0 of 3 with limit 50: it should be 3/);
  some(group((result) => { result.group = 'L5'; }), /layer=L4 in group L5/);
  some(group((result) => { result.group = 'units'; }), /is not a row of group units/);
  some(group((result) => { result.group = 'implements'; }), /group=implements is not one of/);
  some(group((result) => { result.id = 'a_other'; }), /the answer is of a_other/);
  some(group((result) => { result.offset = 50; result.rows = []; }, 'the unit names'), /the answer has offset=50, the request offset=0/);
});

test('a list of the reach is held to its mark, its order and the one command the whole downward reach has', () => {
  const list = (name, change) => faultsOf('reach', name, change);
  some(list('everything a workflow reaches', (result) => { result.rows.reverse(); }), /is before rows\[\d\] in the order/);
  some(list('everything a workflow reaches', (result) => { result.head.title = 'reach.up.all'; }), /is not the title of this list \(reach\.down\.all\)/);
  some(list('everything a workflow reaches', (result) => { result.head.field = null; }), /null together/);
  some(list('everything a workflow reaches', (result) => { result.head.field = 'total'; }), /neither the output itself nor items/);
  some(list('everything a workflow reaches', (result) => { result.head.subject.id = 'n_other'; }), /head\.subject is not the Node asked for/);
  some(list('everything a workflow reaches', (result) => { result.rows[2].why.via.status = 'suggested'; }), /of the confirmed part and was reached by a suggested Edge/);
  some(list('everything a workflow reaches', (result) => { result.rows[0].why.via.type = 'related_to'; }), /is of type related_to/);
  some(list('the Nodes one layer adds when suggested Edges are followed', (result) => { result.rows[0].why.basis = 'confirmed'; }), /basis=confirmed in a list of mark suggested/);
  some(list('the Nodes one layer adds when suggested Edges are followed', (result) => { result.rows[0].layer = 'L4'; }), /layer=L4 in a list of L3/);
  some(list('the Nodes one layer adds when suggested Edges are followed', (result) => { result.head.cli = 'inspan impact n_dom_order --project /work/app'; result.head.field = ''; }), /only the whole downward reach and its confirmed part have a command/);
  some(list('the files of one step', (result) => { result.rows.reverse(); }), /is before rows\[0\] in the order/);
  some(list('the files of one step', (result) => { result.rows[0].bindings[0].node.layer = 'L3'; }), /names a Node outside L4/);
  some(list('the files of one step', (result) => { result.rows[0].why.nodes = 3; }), /why\.nodes=3 with 2 bindings/);
  some(list('the files of one step', (result) => { result.rows[0].bindings[0].locator = 'x'; }), /locator is in no sample/);
  some(list('the breaks', (result) => { result.rows[0].why.kind = 'reach'; }), /why\.kind=reach is not break/);
  some(list('the breaks', (result) => { result.total = 1; }), /2 rows from 0 of 1/);
  some(list('the breaks', (result) => { result.query.mark = 'files'; }), /the answer has mark=files, the request mark=breaks/);
});

test('a page whose rows name their bindings carries fewer of them only after its texts, and its cut says how many', () => {
  const files = 'a page of files whose rows carry fewer bindings to stay within the cap';
  const rules = 'the rules of a path whose rows carry fewer bindings to stay within the cap';
  const last = values.cutChars[values.cutChars.length - 1];
  assert.deepEqual(values.bindingSteps, [3, 1]);
  assert.deepEqual(sample('reach', files).result.cut, { chars: last, bindings: values.bindingSteps[0] });
  assert.deepEqual(sample('fileGroup', rules).result.cut, { chars: last, bindings: values.bindingSteps[1] });
  some(faultsOf('reach', files, (result) => { result.rows[0].bindings.push(result.rows[0].bindings[0]); }), /rows\[0\] carries 4 of 8 bindings/);
  some(faultsOf('reach', files, (result) => { result.cut = { chars: last }; }), /rows\[0\] carries 3 of 8 bindings/);
  some(faultsOf('reach', files, (result) => { result.cut.chars = values.cutChars[0]; }), /is not a step of the contract/);
  some(faultsOf('reach', files, (result) => { result.cut.bindings = 2; }), /is not a step of the contract/);
  some(faultsOf('fileGroup', rules, (result) => { result.rows[0].bindings = []; }), /rows\[0\] carries 0 of 7 bindings/);
  some(faultsOf('fileGroup', rules, (result) => { result.cut = { chars: last }; }), /rows\[0\] carries 1 of 7 bindings/);
  // Only those two: a page of Nodes, of the bindings of a layer or of workflows has no bindings to carry fewer of.
  some(faultsOf('reach', 'a page whose texts were cut to stay within the cap', (result) => { result.cut = { chars: last, bindings: 3 }; }), /is not a step of the contract/);
  some(faultsOf('fileGroup', 'a page whose texts were cut to stay within the cap', (result) => { result.cut = { chars: last, bindings: 1 }; }), /is not a step of the contract/);
  // The page may read the number, and of a ladder it may not.
  assert.equal(strict('reach', sample('reach', files)).result.cut.bindings, 3);
  assert.equal(strict('fileGroup', sample('fileGroup', rules)).result.cut.bindings, 1);
  const cutLadder = Object.keys(CONTRACT.routes.ladder.samples).find((name) => sample('ladder', name).result.cut !== null);
  assert.throws(() => strict('ladder', sample('ladder', cutLadder)).result.cut.bindings, /the page read result\.cut\.bindings of/);
});

test('the list of workflows carries the numbers of each ladder, and the launcher counts those with a break', () => {
  const list = (name, change) => faultsOf('workflows', name, change);
  some(list('the workflows', (result) => { result.rows[0].reach.breaks = 9; }), /is not four counts with the breaks among the Nodes reached/);
  some(list('the workflows', (result) => { result.rows[0].why.kind = 'breaks'; }), /why\.kind=breaks in a list with breaks=null/);
  some(list('the workflows', (result) => { result.rows[0].layer = 'L2'; }), /layer=L2 in the list of workflows/);
  some(list('the workflows', (result) => { delete result.rows[0].reach; }), /lacks "reach"/);
  some(list('the workflows with a break', (result) => { result.rows[0].reach.breaks = 0; }), /has 0 breaks in the list of breaks=some/);
  some(list('the workflows with a break', (result) => { result.head.cli = 'inspan list --project /work/app'; result.head.field = 'total'; }), /a narrowed list of workflows has no command/);
  some(list('the workflows without a break', (result) => { result.head.title = 'workflows.all'; }), /is not the title of this list \(workflows\.none\)/);
  const launcher = (change) => {
    const entry = launcherSample('a model whose workflows break');
    change(entry);
    return launcherFaults(entry);
  };
  some(launcher((entry) => { entry.number = 3; }), /the workflows with a break are among the workflows/);
  some(launcher((entry) => { entry.opens = { kind: 'workflows', breaks: 'none' }; }), /the contract says/);
  some(launcher((entry) => { entry.opens = { kind: 'workflows' }; }), /opens lacks "breaks"/);
  some(launcher((entry) => { entry.of = null; }), /of is null; the samples have number/);
  some(launcher((entry) => { entry.unknown = 'no_ledger'; }), /unknown is string/);
});

test('the lens a target opens with is decided by the entry, in one named function', () => {
  const { lens, addresses } = values;
  assert.deepEqual([lens.function, lens.module], ['defaultLens', 'wiring.mjs']);
  assert.deepEqual(lens.lenses, ['connections', 'down', 'up', 'scope']);
  assert.deepEqual(lens.entries, { walk: 'connections', link: 'connections', search: 'connections', workflows: 'down', rules: 'scope' });
  for (const lensOf of Object.values(lens.entries)) assert.ok(lens.lenses.includes(lensOf));
  assert.deepEqual(Object.keys(addresses), ['node', 'reach', 'rule', 'file', 'review']);
  assert.equal(addresses.reach.replace('{id}', 'n_dom_order').replace('{dir}', values.dirs[0]), '#focus/node/n_dom_order/down');
});

test('the saved answers of the real file route pass every check, and the page may read each code relation of a group by name', () => {
  // realAnswers: what GET /api/focus/file/{id} answered for every file of a fixture of tests/test_gui_lens.py, which holds them equal
  // to the route. A group's `relations` is keyed by relation: the page reads a relation the group may not have, and that is no fault.
  const { answers } = CONTRACT.realAnswers.file;
  assert.ok(answers.length >= 3);
  const relations = new Set();
  for (const saved of answers) {
    const answer = structuredClone(saved);
    assert.deepEqual(answerFaults('file', answer, requestOf('file', answer)), [], answer.result.target.id);
    const said = [];
    const page = strict('file', answer, (sentence) => said.push(sentence));
    const readAll = (value) => { if (value !== null && typeof value === 'object') for (const key of Object.keys(value)) readAll(value[key]); };
    readAll(page);
    for (const group of page.result.groups) {
      for (const name of values.codeRelations) if (group.relations[name] !== undefined) relations.add(name);
    }
    assert.deepEqual(said, [], answer.result.target.id);
  }
  assert.deepEqual([...relations].sort(), [...values.codeRelations].sort(), 'every code relation is in a saved answer');
});

test('a read of a field no sample has is reported and throws', () => {
  const said = [];
  const answer = strict('ladder', sample('ladder', 'a workflow whose reach breaks'), (sentence) => said.push(sentence));
  assert.equal(answer.result.steps[3].files, 4);
  assert.equal(answer.result.breaks.rows[1].why.review, null);
  assert.throws(() => answer.result.breaks.rows[0].why.closes, /no sample of lens-contract\.json has that field/);
  assert.throws(() => answer.result.verdict, /the page read result\.verdict of \/api\/focus\/node\/\{id\}\/reach/);
  const list = strict('reach', sample('reach', 'the files of one step'));
  assert.throws(() => list.result.rows[0].locator, /\?kind=reach: no sample/);
  assert.equal(said.length, 2);
});
