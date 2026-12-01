// The contract of the answers of stage P3 (lens-contract.json) for the page's tests: its samples to build
// answers from, and the checks every request and every answer of a stand-in server goes through. The
// same file is held against the real routes by tests/test_gui_lens.py (ContractTests), so neither side
// can leave it without a test failing.
//
// The routes, all GET: `ladder` (the reach of one Node in one direction), `rule` (rule Focus), `file`
// and `fileGroup` (file Focus and every row of one of its groups), and two kinds of /api/find: `reach`
// (the lists behind the numbers of a ladder) and `workflows` (as P3 made it: each row carries its reach
// numbers). The launcher `workflows` of GET /api/home is held by `launcherFaults`. An answer is held to
// the shape of its route's samples (a field, a JSON type or a null no sample shows is a fault) and to
// what the contract says of its values: the lists of `values`, the order of rows, the caps, and the
// sums that make the numbers true.
import { readFileSync } from 'node:fs';
import { shapeFaults, shapeOf, strictOf } from './contract-shape.mjs';
import { byCodePoint } from './focus-contract.mjs';

export { byCodePoint };
export const CONTRACT = JSON.parse(readFileSync(new URL('./lens-contract.json', import.meta.url), 'utf8'));
const FILE = 'lens-contract.json';
const FIND = '/api/find';
const ID = '[A-Za-z0-9_-]{3,80}';
const PATHS = [['ladder', new RegExp(`^/api/focus/node/(${ID})/reach$`)], ['rule', new RegExp(`^/api/focus/rule/(${ID})$`)],
  ['file', new RegExp(`^/api/focus/file/(${ID})$`)], ['fileGroup', new RegExp(`^/api/focus/file/(${ID})/group$`)]];
const NODE_ID = new RegExp(`^${ID}$`);
const REACH = new RegExp(CONTRACT.values.reachArgument.pattern);
const SHAPES = new Map(Object.entries(CONTRACT.routes).map(([name, route]) => [name, shapeOf(Object.values(route.samples), route.opaque)]));
const LAUNCHER = shapeOf(Object.values(CONTRACT.launchers));

// The route a request belongs to, or null when the contract names none for that path, method and kind.
export function routeOf(path, params = {}, method = 'GET') {
  if (method !== 'GET') return null;
  if (path === FIND) return params && CONTRACT.values.kinds.includes(params.kind) ? params.kind : null;
  const found = PATHS.find(([, pattern]) => pattern.test(path));
  return found ? found[0] : null;
}

// The id a path of the Focus routes names, or null.
export function idOf(path) {
  for (const [, pattern] of PATHS) {
    const found = pattern.exec(path);
    if (found) return found[1];
  }
  return null;
}

// A copy of one sample: sample('ladder', 'a workflow whose reach breaks').
export function sample(route, name) {
  const found = CONTRACT.routes[route] && CONTRACT.routes[route].samples[name];
  if (!found) throw new Error(`${FILE} has no sample "${name}" of ${route}`);
  return structuredClone(found);
}

// A copy of one error sample, {status, body}.
export function errorSample(name) {
  const found = CONTRACT.errors[name];
  if (!found) throw new Error(`${FILE} has no error "${name}"`);
  return structuredClone(found);
}

// A copy of one sample of the launcher `workflows` as GET /api/home carries it from P3 on.
export function launcherSample(name) {
  const found = CONTRACT.launchers[name];
  if (!found) throw new Error(`${FILE} has no launcher "${name}"`);
  return structuredClone(found);
}

// The value of the argument `reach` of kind=suggested_edges for the path from `target` to `node`.
export const reachArgument = (dir, target, node) => CONTRACT.values.reachArgument.form.replace('{dir}', dir).replace('{target}', target).replace('{node}', node);

// What is wrong with a request for the review queue that carries `reach` (the rest of that request is
// review-contract.json's business).
export function reachArgumentFaults(params) {
  const given = params || {};
  const faults = [];
  if (typeof given.reach !== 'string' || !REACH.test(given.reach)) faults.push(`reach=${given.reach} is not ${CONTRACT.values.reachArgument.form}`);
  for (const key of CONTRACT.values.reachArgument.alone) if (given[key] !== undefined) faults.push(`reach is given alone: not with "${key}"`);
  return faults;
}

const count = (value) => Number.isInteger(value) && value >= 0;
const chars = (text) => [...text].length;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const bytes = (answer) => Buffer.byteLength(JSON.stringify(answer), 'utf8');
const before = (a, b) => (a.map((part, i) => (typeof part === 'number' ? part - b[i] : byCodePoint(part, b[i]))).find((difference) => difference) || 0) < 0;

// What is wrong with a request, as a list of sentences: a path, a method or a kind the contract does not
// name, an argument the route does not take, a required argument that is missing, or a value outside the
// ones the contract lists. Numbers are numbers here (the page's api module writes the query string).
export function requestFaults(path, params, { method = 'GET' } = {}) {
  const given = params || {};
  const name = routeOf(path, given, method);
  if (!name) return [`${method === 'GET' ? '' : `${method} `}${path}${path === FIND ? ` kind=${given.kind}` : ''} is no route of ${FILE}`];
  const { values } = CONTRACT;
  const { accepted, required } = CONTRACT.routes[name].arguments;
  const faults = Object.keys(given).filter((key) => !accepted.includes(key)).map((key) => `${name} does not take "${key}"`);
  for (const key of required) if (given[key] === undefined) faults.push(`${name} needs "${key}"`);
  const one = (key, allowed) => {
    if (given[key] !== undefined && !allowed.includes(given[key])) faults.push(`${key}=${given[key]} is not one of ${allowed.join(', ')}`);
  };
  if (name === 'ladder' || name === 'reach') one('dir', values.dirs);
  if (name === 'reach') {
    one('layer', values.layers);
    one('mark', values.reachMarks);
    if (given.node !== undefined && !NODE_ID.test(given.node)) faults.push(`node=${given.node} is no Node ID`);
  }
  if (name === 'workflows') one('breaks', values.breaks);
  if (name === 'fileGroup') one('group', values.fileGroups);
  if (given.limit !== undefined && !(Number.isInteger(given.limit) && given.limit >= 1 && given.limit <= values.page)) faults.push(`limit=${given.limit} is not 1..${values.page}`);
  if (given.offset !== undefined && !count(given.offset)) faults.push(`offset=${given.offset} is not a count`);
  return faults;
}

// A row of Nodes of a list: its values, and the lengths the server keeps.
function nodeRowFaults(row, at, most) {
  const { values } = CONTRACT;
  const faults = [];
  if (!values.layers.includes(row.layer)) faults.push(`${at}.layer=${row.layer} is not a layer`);
  if (!values.lifecycles.includes(row.lifecycle)) faults.push(`${at}.lifecycle=${row.lifecycle} is not one of ${values.lifecycles.join(', ')}`);
  for (const field of ['key', 'type']) if (chars(row[field]) > values.keyChars) faults.push(`${at}.${field} has more than ${values.keyChars} characters`);
  if (most !== null && chars(row.title) > most) faults.push(`${at}.title has more than ${most} characters`);
  if (!same(row.marks.missing, values.expectations.filter((name) => row.marks.missing.includes(name)))) faults.push(`${at}.marks.missing=${row.marks.missing.join()} is not a part of ${values.expectations.join(', ')} in this order`);
  return faults;
}

// The rows of breaks of a ladder or of the list of breaks: what a break is, its entry and the order.
function breakFaults(rows, dir, target, where) {
  const { values } = CONTRACT;
  const faults = [];
  rows.forEach((row, index) => {
    const at = `${where}[${index}]`;
    const { why } = row;
    if (why.kind !== 'break') return faults.push(`${at}.why.kind=${why.kind} is not break`);
    if (!values.bases.includes(why.basis)) faults.push(`${at}.why.basis=${why.basis} is not one of ${values.bases.join(', ')}`);
    if (!(why.depth >= 1)) faults.push(`${at}.why.depth=${why.depth}: a reached Node is at least one step away`);
    if (!why.missing.length || !same(why.missing, row.marks.missing)) faults.push(`${at}.why.missing=${why.missing.join()} is not what the Node lacks (${row.marks.missing.join()})`);
    if (!count(why.suggestedBindings) || (why.suggestedBindings && !why.missing.includes('implements'))) faults.push(`${at}.why.suggestedBindings=${why.suggestedBindings}: only a suggested implements binding can close a break`);
    if (dir === 'up' && row.layer === 'L0') faults.push(`${at} is of L0: in the upward reach L0 is never a break`);
    if (why.review !== null) {
      const address = values.addresses.review.replace('{dir}', dir).replace('{target}', target).replace('{id}', row.id);
      if (!(why.review.suggested >= 1) || why.review.address !== address) faults.push(`${at}.why.review=${JSON.stringify(why.review)} is not {${address}, suggested >= 1}`);
      if (why.basis === 'confirmed') faults.push(`${at} is reached through confirmed Edges only: its path has no suggested Edge to review`);
    } else if (why.basis === 'suggested') faults.push(`${at} is reached through a suggested Edge and has no review entry`);
    const last = index ? rows[index - 1] : null;
    const whole = (text) => !(chars(text) === values.keyChars && text.endsWith(values.ellipsis));
    if (last && last.why.kind === 'break' && whole(row.key) && whole(last.key) && before([why.depth, row.key, row.id], [last.why.depth, last.key, last.id])) faults.push(`${at} is before ${where}[${index - 1}] in the order of the contract`);
    return null;
  });
  return faults;
}

function ladderFaults(answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  const faults = [];
  if (!values.dirs.includes(result.dir)) return [`dir=${result.dir} is not one of ${values.dirs.join(', ')}`];
  if (!same(result.steps.map((step) => step.layer), values.layers)) return [`the steps are ${result.steps.map((step) => step.layer).join(', ')}: not the ${values.steps} layers in order`];
  for (const name of ['confirmed', 'suggested', 'files']) {
    if (result.steps.some((step) => !count(step[name])) || !count(result.total[name])) return [`${name} is a count in every step and in total`];
  }
  if (!count(result.total.nodes)) return ['total.nodes is a count'];
  const sum = (name) => result.steps.reduce((found, step) => found + step[name], 0);
  for (const name of ['confirmed', 'suggested']) if (result.total[name] !== sum(name)) faults.push(`total.${name}=${result.total[name]} is not the sum of the steps (${sum(name)})`);
  if (result.total.nodes !== result.total.confirmed + result.total.suggested) faults.push(`total.nodes=${result.total.nodes} is not every Node reached (${result.total.confirmed + result.total.suggested})`);
  if (result.total.files > sum('files') || result.total.files < Math.max(...result.steps.map((step) => step.files))) faults.push(`total.files=${result.total.files} is not between the largest step and the sum of the steps`);
  const { breaks } = result;
  if (breaks.total > result.total.confirmed + result.total.suggested) faults.push(`${breaks.total} breaks among ${result.total.confirmed + result.total.suggested} Nodes reached`);
  if (breaks.rows.length !== Math.min(values.breaksMax, breaks.total)) faults.push(`${breaks.rows.length} break rows of ${breaks.total}: it should be ${Math.min(values.breaksMax, breaks.total)}`);
  if (result.cut !== null && !values.cutChars.includes(result.cut.chars)) faults.push(`cut=${JSON.stringify(result.cut)} is not a step of the contract`);
  breaks.rows.forEach((row, index) => faults.push(...nodeRowFaults(row, `breaks.rows[${index}]`, result.cut ? result.cut.chars : null)));
  faults.push(...breakFaults(breaks.rows, result.dir, result.target.id, 'breaks.rows'));
  if (bytes(answer) > values.focusBytes) faults.push(`the answer has ${bytes(answer)} bytes; the most is ${values.focusBytes}`);
  return faults;
}

// The cut of rule Focus and file Focus: null, or {rows, chars} of the steps of the contract.
function cutFaults(cut) {
  const { values } = CONTRACT;
  if (cut === null) return [];
  return values.rowSteps.includes(cut.rows) && values.cutChars.includes(cut.chars) ? [] : [`cut=${JSON.stringify(cut)} is not of the steps of the contract`];
}

// How many rows a list of a Focus answer carries: its own most, its total, and the rows of a cut.
const carried = (most, total, cut) => Math.min(most, total, cut ? cut.rows : most);

function ruleFaults(answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  const faults = cutFaults(result.cut);
  const c = result.coverage;
  if (!values.ruleStatuses.includes(result.status)) faults.push(`status=${result.status} is not one of ${values.ruleStatuses.join(', ')}`);
  if (c.judged !== c.follows + c.deviates + c.mixed || c.inScope !== c.judged + c.linked + c.unjudged) faults.push('coverage does not add up');
  if (result.deviates.total !== c.deviates) faults.push(`deviates.total=${result.deviates.total} is not coverage.deviates (${c.deviates})`);
  if (result.unjudged.total !== c.unjudged) faults.push(`unjudged.total=${result.unjudged.total} is not coverage.unjudged (${c.unjudged})`);
  if (result.status !== 'scoped' && c.inScope) faults.push(`a rule of status ${result.status} has no file in its scope`);
  if (result.status === 'unscoped' && (result.patterns.total || result.issues.total)) faults.push('a Node that declares no appliesTo has no glob and no issue');
  if ((result.status === 'scoped') !== (result.patterns.total > 0)) faults.push(`status=${result.status} with ${result.patterns.total} usable globs`);
  for (const [name, most, rows] of [['patterns', values.patternsMax, result.patterns.rows], ['issues', values.issuesMax, result.issues.rows], ['deviates', values.deviatesRows, result.deviates.rows]]) {
    const wanted = carried(most, result[name].total, result.cut);
    if (rows.length !== wanted) faults.push(`${name} carries ${rows.length} rows of ${result[name].total}; it should carry ${wanted}`);
  }
  const { folders } = result.unjudged;
  if (folders.length > carried(values.foldersMax, values.foldersMax, result.cut)) faults.push(`${folders.length} folder rows; the most is ${carried(values.foldersMax, values.foldersMax, result.cut)}`);
  if (folders.length && folders.reduce((found, row) => found + row.files, 0) !== c.unjudged) faults.push('the folder rows do not hold every unjudged file once');
  if (!folders.length && c.unjudged && !(result.cut && result.cut.rows === 0)) faults.push('unjudged files and no folder row');
  result.deviates.rows.forEach((row, index) => {
    if (row.judgement !== 'deviates') faults.push(`deviates.rows[${index}].judgement=${row.judgement}`);
    if (row.bindings.length !== Math.min(values.bindingsMax, row.bindingTotal)) faults.push(`deviates.rows[${index}] carries ${row.bindings.length} of ${row.bindingTotal} bindings`);
    if (index && before([row.path, row.id], [result.deviates.rows[index - 1].path, result.deviates.rows[index - 1].id]) && !row.path.startsWith(values.ellipsis)) faults.push(`deviates.rows[${index}] is before the row above it in the order of the contract`);
  });
  for (const pattern of result.patterns.rows) if (chars(pattern) > values.patternChars) faults.push(`a glob has more than ${values.patternChars} characters`);
  for (const issue of result.issues.rows) if (chars(issue.problem) > values.problemChars) faults.push(`a problem has more than ${values.problemChars} characters`);
  if (bytes(answer) > values.focusBytes) faults.push(`the answer has ${bytes(answer)} bytes; the most is ${values.focusBytes}`);
  return faults;
}

// A row of a file's group of Nodes: one binding.
function bindingRowFaults(row, key, at) {
  const { values } = CONTRACT;
  const faults = [];
  if (row.layer !== key) faults.push(`${at}.layer=${row.layer} in group ${key}`);
  if (!values.codeRelations.includes(row.relation)) faults.push(`${at}.relation=${row.relation} is not one of ${values.codeRelations.join(', ')}`);
  if (!values.statuses.includes(row.status)) faults.push(`${at}.status=${row.status} is not one of ${values.statuses.join(', ')}`);
  if (chars(row.key) > values.keyChars) faults.push(`${at}.key has more than ${values.keyChars} characters`);
  if (row.unit !== null && chars(row.unit) > values.unitChars) faults.push(`${at}.unit has more than ${values.unitChars} characters`);
  if (row.nodePath !== null && chars(row.nodePath) > values.nodePathChars) faults.push(`${at}.nodePath has more than ${values.nodePathChars} characters`);
  return faults;
}

// The bindings a row of a page carries: bindingsMax, or fewer when the page was cut to a step of bindingSteps.
const bindingsOf = (cut) => (cut !== null && cut.bindings !== undefined ? cut.bindings : CONTRACT.values.bindingsMax);

// A row of the rules of a file's path; `most` is the number of bindings a row carries.
function ruleRowFaults(row, at, most = CONTRACT.values.bindingsMax) {
  const { values } = CONTRACT;
  const faults = [];
  if (!values.judgements.includes(row.judgement)) faults.push(`${at}.judgement=${row.judgement} is not one of ${values.judgements.join(', ')}`);
  if (row.bindings.length !== Math.min(most, row.bindingTotal)) faults.push(`${at} carries ${row.bindings.length} of ${row.bindingTotal} bindings`);
  if (row.scope !== null && row.scope.matched.length !== Math.min(values.matchedMax, row.scope.matchedTotal)) faults.push(`${at}.scope carries ${row.scope.matched.length} of ${row.scope.matchedTotal} globs`);
  if (row.scope === null && !row.bindingTotal) faults.push(`${at} is neither in the scope of the rule nor bound to it`);
  if ((row.judgement === 'unjudged') !== (row.bindingTotal === 0)) faults.push(`${at}.judgement=${row.judgement} with ${row.bindingTotal} bindings`);
  return faults;
}

function fileFaults(answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  const faults = cutFaults(result.cut);
  if (result.target.condition !== null && !values.conditions.includes(result.target.condition)) faults.push(`target.condition=${result.target.condition}`);
  if (chars(result.target.path) > values.pathChars) faults.push(`target.path has more than ${values.pathChars} characters`);
  if (result.units.rows.length !== carried(values.unitsMax, result.units.total, result.cut)) faults.push(`units carries ${result.units.rows.length} names of ${result.units.total}`);
  const keys = result.groups.map((group) => group.key);
  if (!same(keys, values.layers.filter((layer) => keys.includes(layer)))) faults.push(`the groups are ${keys.join(', ')}: not layers in order, each once`);
  result.groups.forEach((group) => {
    const at = `group ${group.key}`;
    if (group.total < 1 || group.confirmed + group.suggested !== group.total) faults.push(`${at}: confirmed and suggested do not add up to total (${group.total})`);
    if (Object.values(group.relations).reduce((found, n) => found + n, 0) !== group.total || Object.keys(group.relations).some((name) => !values.codeRelations.includes(name))) faults.push(`${at}: relations do not add up to total`);
    if (group.nodes < 1 || group.nodes > group.total) faults.push(`${at}: ${group.nodes} Nodes of ${group.total} bindings`);
    if (group.line !== (group.confirmed ? 'solid' : 'dotted')) faults.push(`${at}: line=${group.line} with ${group.confirmed} confirmed`);
    if (group.rows.length !== carried(values.groupRows, group.total, result.cut)) faults.push(`${at} carries ${group.rows.length} rows of ${group.total}`);
    group.rows.forEach((row, index) => faults.push(...bindingRowFaults(row, group.key, `${at} rows[${index}]`)));
  });
  if (result.rules === null) {
    // Core has no answer for the rules of a file that follows or deviates from a Node the model cannot read.
    if (result.left.unreadableNodes < 1 || result.cli !== null) faults.push('rules is null only beside an unreadable Node, and then no command is named');
  } else {
    if (result.rules.total !== result.rules.summary.rules) faults.push(`rules.total=${result.rules.total} is not summary.rules (${result.rules.summary.rules})`);
    if (result.rules.rows.length !== carried(values.rulesMax, result.rules.total, result.cut)) faults.push(`rules carries ${result.rules.rows.length} rows of ${result.rules.total}`);
    result.rules.rows.forEach((row, index) => faults.push(...ruleRowFaults(row, `rules.rows[${index}]`)));
  }
  if ((result.cli === null) !== (result.field === null)) faults.push('cli and field are null together');
  if (!count(result.left.unreadableNodes)) faults.push('left.unreadableNodes is a count');
  if (bytes(answer) > values.focusBytes) faults.push(`the answer has ${bytes(answer)} bytes; the most is ${values.focusBytes}`);
  return faults;
}

// How many rows a page carries, and its cut: null, {chars} of cutChars, or on a page whose rows name their bindings (`named`:
// the files of a reach, the rules of a file) {chars, bindings}, tried after the texts: chars the last of cutChars, bindings of bindingSteps.
function pageFaults(result, named = false) {
  const { values } = CONTRACT;
  const faults = [];
  if (!(result.limit >= 1 && result.limit <= values.page)) faults.push(`limit=${result.limit} is not 1..${values.page}`);
  const expected = Math.max(0, Math.min(result.limit, result.total - result.offset));
  if (result.rows.length !== expected) faults.push(`${result.rows.length} rows from ${result.offset} of ${result.total} with limit ${result.limit}: it should be ${expected}`);
  const { cut } = result;
  const step = cut === null || (cut.bindings === undefined ? values.cutChars.includes(cut.chars)
    : named && cut.chars === values.cutChars[values.cutChars.length - 1] && values.bindingSteps.includes(cut.bindings));
  if (!step) faults.push(`cut=${JSON.stringify(cut)} is not a step of the contract`);
  return faults;
}

function fileGroupFaults(answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  if (!values.fileGroups.includes(result.group)) return [`group=${result.group} is not one of ${values.fileGroups.join(', ')}`];
  const faults = pageFaults(result, result.group === 'rules');
  result.rows.forEach((row, index) => {
    const at = `rows[${index}]`;
    const wanted = result.group === 'units' ? ['name'] : result.group === 'rules' ? ['judgement', 'scope', 'bindingTotal'] : ['relation', 'status', 'nodePath'];
    if (wanted.some((field) => !(field in row))) return faults.push(`${at} is not a row of group ${result.group}`);
    if (result.group === 'units') { if (chars(row.name) > values.unitChars) faults.push(`${at}.name has more than ${values.unitChars} characters`); }
    else if (result.group === 'rules') faults.push(...ruleRowFaults(row, at, bindingsOf(result.cut)));
    else faults.push(...bindingRowFaults(row, result.group, at));
    return null;
  });
  if (bytes(answer) > values.listBytes) faults.push(`the answer has ${bytes(answer)} bytes; the most is ${values.listBytes}`);
  return faults;
}

function listFaults(kind, answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  if (result.kind !== kind) return [`the answer is of kind ${result.kind}, not ${kind}`];
  const faults = pageFaults(result, kind === 'reach' && result.query.mark === 'files');
  const { query, head } = result;
  const title = kind === 'reach' ? `reach.${query.dir}.${query.mark || 'all'}` : `workflows.${query.breaks || 'all'}`;
  if (head.title !== title || !values.titles.includes(title)) faults.push(`head.title=${head.title} is not the title of this list (${title})`);
  if ((head.cli === null) !== (head.field === null)) faults.push('head.cli and head.field are null together: a command without the place of its number says nothing');
  const most = result.cut ? result.cut.chars : null;
  if (kind === 'workflows') {
    if (head.subject !== null) faults.push('the list of workflows has no subject');
    if (head.cli !== null && query.breaks !== null) faults.push('a narrowed list of workflows has no command');
    result.rows.forEach((row, index) => {
      const at = `rows[${index}]`;
      faults.push(...nodeRowFaults(row, at, most));
      if (row.layer !== 'L1') faults.push(`${at}.layer=${row.layer} in the list of workflows`);
      if (row.why.kind !== (query.breaks === null ? 'layer' : 'breaks')) faults.push(`${at}.why.kind=${row.why.kind} in a list with breaks=${query.breaks}`);
      if (Object.values(row.reach).some((n) => !count(n)) || row.reach.breaks > row.reach.confirmed + row.reach.suggested) faults.push(`${at}.reach=${JSON.stringify(row.reach)} is not four counts with the breaks among the Nodes reached`);
      if (query.breaks !== null && (row.reach.breaks > 0) !== (query.breaks === 'some')) faults.push(`${at} has ${row.reach.breaks} breaks in the list of breaks=${query.breaks}`);
      if (index && before([row.key, row.id], [result.rows[index - 1].key, result.rows[index - 1].id])) faults.push(`${at} is before rows[${index - 1}] in the order of the contract`);
    });
  } else {
    if (!values.dirs.includes(query.dir)) faults.push(`query.dir=${query.dir}`);
    if (!head.subject || head.subject.kind !== 'node' || head.subject.id !== query.node) faults.push(`head.subject is not the Node asked for (${query.node})`);
    const named = query.dir === 'down' && query.layer === null && [null, 'confirmed'].includes(query.mark);
    if (head.cli !== null && !named) faults.push(`head.cli=${head.cli}: only the whole downward reach and its confirmed part have a command`);
    if (head.field !== null && !['', 'items'].includes(head.field)) faults.push(`head.field=${head.field} is neither the output itself nor items`);
    if (query.mark === 'breaks') faults.push(...breakFaults(result.rows, query.dir, query.node, 'rows'));
    result.rows.forEach((row, index) => {
      const at = `rows[${index}]`;
      const last = index ? result.rows[index - 1] : null;
      if (query.mark === 'files') {
        if (row.why.kind !== 'bound') return faults.push(`${at}.why.kind=${row.why.kind} in a list of files`);
        if (row.condition !== null && !values.conditions.includes(row.condition)) faults.push(`${at}.condition=${row.condition}`);
        if (row.bindings.length !== Math.min(bindingsOf(result.cut), row.bindingTotal) || row.bindingTotal < 1) faults.push(`${at} carries ${row.bindings.length} of ${row.bindingTotal} bindings`);
        if (!(row.why.nodes >= 1 && row.why.nodes <= row.bindingTotal)) faults.push(`${at}.why.nodes=${row.why.nodes} with ${row.bindingTotal} bindings`);
        if (query.layer !== null && row.bindings.some((binding) => binding.node.layer !== query.layer)) faults.push(`${at} names a Node outside ${query.layer}`);
        if (chars(row.path) > (most === null ? values.pathChars : Math.min(most, values.pathChars))) faults.push(`${at}.path is longer than the page allows`);
        if (last && !row.path.startsWith(values.ellipsis) && !last.path.startsWith(values.ellipsis) && before([row.path, row.id], [last.path, last.id])) faults.push(`${at} is before rows[${index - 1}] in the order of the contract`);
        return null;
      }
      faults.push(...nodeRowFaults(row, at, most));
      if (query.layer !== null && row.layer !== query.layer) faults.push(`${at}.layer=${row.layer} in a list of ${query.layer}`);
      if (query.mark === 'breaks') return null;
      if (row.why.kind !== 'reach') return faults.push(`${at}.why.kind=${row.why.kind} in a list of Nodes reached`);
      if (!values.bases.includes(row.why.basis) || (query.mark !== null && row.why.basis !== query.mark)) faults.push(`${at}.why.basis=${row.why.basis} in a list of mark ${query.mark}`);
      if (!values.edgeTypes.includes(row.why.via.type) || !values.statuses.includes(row.why.via.status)) faults.push(`${at}.why.via is of type ${row.why.via.type} and status ${row.why.via.status}`);
      if (row.why.basis === 'confirmed' && row.why.via.status !== 'confirmed') faults.push(`${at} is of the confirmed part and was reached by a suggested Edge`);
      if (!(row.why.depth >= 1)) faults.push(`${at}.why.depth=${row.why.depth}`);
      if (last && last.why.kind === 'reach' && before([row.why.depth, row.key, row.id], [last.why.depth, last.key, last.id])) faults.push(`${at} is before rows[${index - 1}] in the order of the contract`);
      return null;
    });
  }
  if (bytes(answer) > values.listBytes) faults.push(`the answer has ${bytes(answer)} bytes; the most is ${values.listBytes}`);
  return faults;
}

const VALUES = { ladder: ladderFaults, rule: ruleFaults, file: fileFaults, fileGroup: fileGroupFaults };

// What is wrong with an answer of a route: first its shape against the samples, then, when the shape is
// right, its values. `request` ({path, params}) also holds the answer to what was asked: the id of the
// path, the direction, the group, the kind and the arguments of a list, the offset and the limit.
export function answerFaults(name, answer, request) {
  const faults = shapeFaults(SHAPES.get(name), answer);
  if (faults.length) return faults;
  const found = VALUES[name] ? VALUES[name](answer) : listFaults(name, answer);
  if (!request) return found;
  const params = request.params || {};
  const { result } = answer;
  const id = idOf(request.path);
  if (name === 'ladder' || name === 'rule' || name === 'file') {
    if (result.target.id !== id) found.push(`the answer is of ${result.target.id}, the request of ${id}`);
    if (name === 'ladder' && result.dir !== params.dir) found.push(`the answer has dir=${result.dir}, the request dir=${params.dir}`);
    return found;
  }
  if (name === 'fileGroup') {
    if (result.id !== id) found.push(`the answer is of ${result.id}, the request of ${id}`);
    if (result.group !== params.group) found.push(`the answer has group=${result.group}, the request group=${params.group}`);
  } else {
    if (params.kind !== result.kind) found.push(`the answer has kind=${result.kind}, the request kind=${params.kind}`);
    for (const key of Object.keys(result.query)) {
      const asked = params[key] === undefined ? null : params[key];
      if (result.query[key] !== asked) found.push(`the answer has ${key}=${result.query[key]}, the request ${key}=${asked}`);
    }
  }
  const asked = { offset: params.offset === undefined ? 0 : params.offset, limit: params.limit === undefined ? CONTRACT.values.page : params.limit };
  for (const [key, value] of Object.entries(asked)) if (result[key] !== value) found.push(`the answer has ${key}=${result[key]}, the request ${key}=${value}`);
  return found;
}

// What is wrong with the launcher `workflows` of an answer of GET /api/home (the other six are
// home-contract.json's): its shape, what it opens, and the number within its `of`.
export function launcherFaults(entry) {
  const faults = shapeFaults(LAUNCHER, entry);
  if (faults.length) return faults;
  const { key, opens, ofOpens } = CONTRACT.values.launcher;
  if (entry.key !== key || !same(entry.opens, opens) || !same(entry.ofOpens, ofOpens)) faults.push(`the launcher is ${JSON.stringify({ key: entry.key, opens: entry.opens, ofOpens: entry.ofOpens })}; the contract says ${JSON.stringify(CONTRACT.values.launcher)}`);
  if (!count(entry.number) || !count(entry.of) || entry.number > entry.of) faults.push(`number=${entry.number} of=${entry.of}: the workflows with a break are among the workflows`);
  if (entry.unknown !== null) faults.push(`unknown=${entry.unknown}: the number of workflows is always known`);
  return faults;
}

// The answer as the page gets it: reading a field that no sample of the route has is reported to
// `report` (a sentence) and throws. What the page does with the fields that exist is its own business.
export function strict(name, answer, report = () => {}) {
  const route = CONTRACT.routes[name];
  return strictOf(SHAPES.get(name), answer,
    (field) => `the page read ${field} of ${route.path}${route.kind ? `?kind=${route.kind}` : ''}: no sample of ${FILE} has that field`, report);
}
