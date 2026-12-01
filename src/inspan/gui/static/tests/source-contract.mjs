// The contract of the answers of stage P4 (source-contract.json) for the page's tests: its samples to build
// answers from, and the checks every request and every answer of a stand-in server goes through. The
// same file is held against the real routes by tests/test_gui_source.py (ContractTests), so neither side
// can leave it without a test failing.
//
// The routes, all GET: `source` and `sourceGroup` (the card's two lines and the Source lens of a Node, and
// every row of one part of it), `doc` and `docGroup` (document Focus), `batch` and `batchGroup` (input
// batch Focus), `change` and `changeGroup` (ChangeSet Focus), `fileDoc` (the document at a registered
// file's path), four kinds of /api/find (`documents`, `batches`, `questions`, `changes`) and `search` (its
// groups `change` and `edge` are new). The launchers `documents` and `changes` of GET /api/home are held
// by `launcherFaults`. An answer is held to the shape of its route's samples (a field, a JSON type or a
// null no sample shows is a fault) and to what the contract says of its values: the lists of `values`,
// the caps, and the sums that make the numbers true.
import { readFileSync } from 'node:fs';
import { shapeFaults, shapeOf, strictOf } from './contract-shape.mjs';

export const CONTRACT = JSON.parse(readFileSync(new URL('./source-contract.json', import.meta.url), 'utf8'));
const FILE = 'source-contract.json';
const FIND = '/api/find';
const SEARCH = '/api/search';
const { values } = CONTRACT;
const ID = new RegExp(`^${values.patterns.id}$`);
const DOCUMENT = new RegExp(`^${values.patterns.document}$`);
const FOCUS = ['source', 'doc', 'batch', 'change', 'fileDoc'];
const GROUPS = ['sourceGroup', 'docGroup', 'batchGroup', 'changeGroup'];
const PATHS = Object.entries(CONTRACT.routes).filter(([, route]) => route.path !== FIND && route.path !== SEARCH)
  .map(([name, route]) => [name, new RegExp(`^${route.path.replace('{id}', `(${name.startsWith('doc') ? values.patterns.document : values.patterns.id})`)}$`)]);
const SHAPES = new Map(Object.entries(CONTRACT.routes).map(([name, route]) => [name, shapeOf(Object.values(route.samples), route.opaque)]));
const LAUNCHER = shapeOf(Object.values(CONTRACT.launchers));
const CHANGE_GROUPS = [...values.entities.flatMap((entity) => values.actions.map((action) => `${entity}.${action}`)), 'attempts', 'warnings'];

// The route a request belongs to, or null when the contract names none for that path, method and kind.
export function routeOf(path, params = {}, method = 'GET') {
  if (method !== 'GET') return null;
  if (path === FIND) return params && values.kinds.includes(params.kind) ? params.kind : null;
  if (path === SEARCH) return 'search';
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

// The path of a route for an id: pathOf('doc', 'f_0123456789abcdef').
export const pathOf = (route, id) => CONTRACT.routes[route].path.replace('{id}', id);

// A copy of one sample: sample('source', 'a Node of two batches').
export function sample(route, name) {
  const found = CONTRACT.routes[route] && CONTRACT.routes[route].samples[name];
  if (!found) throw new Error(`${FILE} has no sample "${name}" of ${route}`);
  return structuredClone(found);
}

// A copy of one error sample, {status, body}.
export function errorSample(name) {
  const found = CONTRACT.errors[name];
  if (!found) throw new Error(`${FILE} has no error "${name}"`);
  return structuredClone({ status: found.status, body: found.body });
}

// A copy of one sample of the launchers `documents` and `changes` as GET /api/home carries them from P4 on.
export function launcherSample(name) {
  const found = CONTRACT.launchers[name];
  if (!found) throw new Error(`${FILE} has no launcher "${name}"`);
  return structuredClone(found);
}

// The lens a Node opened from one of the new places opens on (wiring.mjs LENS_ENTRIES), and the page's addresses.
export const lensOf = (from) => values.lensEntries[from] || null;
export const addressOf = (kind, id) => values.addresses[kind].replace('{id}', id);

const count = (value) => Number.isInteger(value) && value >= 0;
const chars = (text) => [...text].length;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const bytes = (answer) => Buffer.byteLength(JSON.stringify(answer), 'utf8');
const rowsIn = (value) => (Array.isArray(value) ? value.length + value.reduce((sum, item) => sum + rowsIn(item), 0)
  : value && typeof value === 'object' ? Object.values(value).reduce((sum, item) => sum + rowsIn(item), 0) : 0);

// What is wrong with a request, as a list of sentences: a path, a method or a kind the contract does not
// name, an argument the route does not take, a required argument that is missing, or a value outside the
// ones the contract lists. Numbers are numbers here (the page's api module writes the query string).
export function requestFaults(path, params, { method = 'GET' } = {}) {
  const given = params || {};
  const name = routeOf(path, given, method);
  if (!name) return [`${method === 'GET' ? '' : `${method} `}${path}${path === FIND ? ` kind=${given.kind}` : ''} is no route of ${FILE}`];
  const { accepted, required } = CONTRACT.routes[name].arguments;
  const faults = Object.keys(given).filter((key) => !accepted.includes(key)).map((key) => `${name} does not take "${key}"`);
  for (const key of required) if (given[key] === undefined) faults.push(`${name} needs "${key}"`);
  const one = (key, allowed) => {
    if (given[key] !== undefined && !allowed.includes(given[key])) faults.push(`${key}=${given[key]} is not one of ${allowed.join(', ')}`);
  };
  const id = (key, pattern, what) => {
    if (given[key] !== undefined && !pattern.test(given[key])) faults.push(`${key}=${given[key]} is no ${what}`);
  };
  if (name === 'sourceGroup') one('part', values.parts);
  if (name === 'docGroup') one('group', values.docGroups);
  if (name === 'batchGroup') {
    one('group', values.batchGroups);
    if (given.document !== undefined && given.group !== 'sections') faults.push('document narrows group sections only');
  }
  if (name === 'changeGroup') one('group', CHANGE_GROUPS);
  id('document', DOCUMENT, 'document ID');
  if (name === 'documents' || name === 'changes') one('every', ['true']);
  if (name === 'batches') one('state', values.batchStates);
  if (name === 'questions') {
    one('blocking', ['true', 'false']);
    id('batch', ID, 'batch ID');
  }
  if (name === 'changes') {
    id('node', ID, 'Node ID');
    if (given.every !== undefined && given.node !== undefined) faults.push('every and node are not given together');
  }
  if (name === 'search') {
    one('kind', values.searchKinds);
    one('layer', values.layers);
    if (typeof given.q !== 'string' || !given.q.trim()) faults.push('q must not be blank');
  }
  if (given.limit !== undefined && !(Number.isInteger(given.limit) && given.limit >= 1 && given.limit <= values.page)) faults.push(`limit=${given.limit} is not 1..${values.page}`);
  if (given.offset !== undefined && !count(given.offset)) faults.push(`offset=${given.offset} is not a count`);
  return faults;
}

// The texts of an answer stay within their limits.
function textFaults(rows, field, most, where) {
  return rows.filter((row) => row[field] !== null && chars(row[field]) > most).map((row) => `${where}.${field} has more than ${most} characters`);
}

function sourceFaults({ result }) {
  const faults = [];
  const { line, lens } = result;
  if (!values.lineStates.includes(line.state)) faults.push(`line.state=${line.state} is not one of ${values.lineStates.join(', ')}`);
  if (line.citation !== null && !values.citations.includes(line.citation)) faults.push(`line.citation=${line.citation} is not one of ${values.citations.join(', ')}`);
  if ((line.state === 'source') !== (line.batch !== null)) faults.push('line.batch is given exactly when the state is source');
  if (values.unknown.includes(line.state) !== (lens === null)) faults.push('the lens is null exactly when there is no readable ledger');
  if ((line.state === values.unknown[0]) !== (line.cli !== null)) faults.push('line.cli is the start line exactly when there is no ledger');
  if (lens) {
    const parts = values.parts.map((part) => lens[part]).filter(Boolean);
    const groups = parts.reduce((sum, part) => sum + part.groups.length, 0);
    if (groups > values.groupsMax) faults.push(`the lens has ${groups} document groups; the most is ${values.groupsMax}`);
    for (const part of parts) {
      if (part.groups.length > part.documents) faults.push('a part has more groups than documents');
      for (const group of part.groups) if (group.rows.length > Math.min(group.total, values.groupRows)) faults.push(`a group of ${group.document.id} has more rows than ${values.groupRows} or its total`);
    }
    if (lens.questions.blocking > lens.questions.total) faults.push('more blocking questions than questions');
  }
  return faults;
}

function docFaults({ result }) {
  const faults = [];
  if (!same(Object.keys(result.states), values.sectionStates)) faults.push(`states has the keys ${Object.keys(result.states).join()}; the contract says ${values.sectionStates.join()}`);
  const open = values.openStates.reduce((sum, state) => sum + result.states[state], 0);
  if (result.open.total !== open) faults.push(`open.total=${result.open.total} is not the sum of the open states (${open})`);
  const layers = result.nodes.layers;
  if (layers.reduce((sum, layer) => sum + layer.total, 0) !== result.nodes.total) faults.push('nodes.total is not the sum of its layers');
  if (result.nodes.exact + result.nodes.approximate !== result.nodes.total) faults.push('nodes.total is not exact and approximate');
  for (const layer of layers) {
    if (!values.layers.includes(layer.layer)) faults.push(`a layer ${layer.layer} is no layer`);
    if (!values.lines.includes(layer.line) || (layer.line === 'solid') !== (layer.exact > 0)) faults.push(`layer ${layer.layer}: line=${layer.line} and ${layer.exact} exact Nodes`);
  }
  if (!same(layers.map((layer) => layer.layer), values.layers.filter((layer) => layers.some((found) => found.layer === layer)))) faults.push('the layers are not in their order');
  return faults;
}

function batchFaults({ result }) {
  const faults = [];
  if (!values.batchStates.includes(result.target.state)) faults.push(`target.state=${result.target.state} is not one of ${values.batchStates.join(', ')}`);
  if (result.sections.groups.length > values.batchGroupsMax) faults.push(`sections has ${result.sections.groups.length} groups; the most is ${values.batchGroupsMax}`);
  faults.push(...textFaults(result.questions.rows, 'text', values.textChars, 'questions.rows[]'));
  if (result.change && result.change.executionStatus !== null && !values.executions.includes(result.change.executionStatus)) faults.push(`change.executionStatus=${result.change.executionStatus}`);
  return faults;
}

function changeFaults({ result }) {
  const faults = [];
  const { target, approval, operations } = result;
  if (!values.executions.includes(target.executionStatus)) faults.push(`target.executionStatus=${target.executionStatus} is not one of ${values.executions.join(', ')}`);
  if (!values.sources.includes(target.source)) faults.push(`target.source=${target.source} is not one of ${values.sources.join(', ')}`);
  if (!values.approvals.includes(approval.status)) faults.push(`approval.status=${approval.status} is not one of ${values.approvals.join(', ')}`);
  if (approval.approvedBy !== null && chars(approval.approvedBy) > values.idChars) faults.push(`approval.approvedBy has more than ${values.idChars} characters`);
  if (operations.groups.length > values.groupsMax) faults.push(`operations has ${operations.groups.length} groups; the most is ${values.groupsMax}`);
  for (const group of operations.groups) {
    if (!values.entities.includes(group.entity) || !values.actions.includes(group.action)) faults.push(`a group ${group.entity}.${group.action} is not of the contract's entities and actions`);
    for (const row of group.rows) if (row.readable !== Boolean(row.node || row.edge || row.file)) faults.push(`target ${row.id}: readable=${row.readable}`);
  }
  if (operations.groups.reduce((sum, group) => sum + group.total, 0) > operations.total) faults.push('the groups count more operations than the total');
  if (result.attempts.total === 0 && result.requestHash !== null) faults.push('a requestHash without an attempt');
  return faults;
}

function listFaults(name, { result }) {
  const faults = [];
  if (result.rows.length > Math.min(result.limit, values.page)) faults.push(`${result.rows.length} rows; the most is ${result.limit}`);
  if (result.total !== null && result.offset + result.rows.length > result.total && result.rows.length) faults.push('rows past the total');
  if (result.head) {
    if ((result.total === null) !== (result.head.unavailable !== null)) faults.push('total is null exactly when the head says the ledger is unavailable');
    if (result.head.unavailable && !values.unknown.includes(result.head.unavailable.state)) faults.push(`head.unavailable.state=${result.head.unavailable.state}`);
    if ((result.head.cli === null) !== (result.head.field === null)) faults.push('head.cli and head.field come together');
    if (values.whyKinds[name]) for (const row of result.rows) if (!values.whyKinds[name].includes(row.why.kind)) faults.push(`a row's why.kind=${row.why.kind} is not one of ${values.whyKinds[name].join(', ')}`);
  }
  if (name === 'questions') faults.push(...textFaults(result.rows, 'text', values.textChars, 'rows[]'));
  return faults;
}

const VALUES = { source: sourceFaults, doc: docFaults, batch: batchFaults, change: changeFaults };

// What is wrong with an answer of a route: first its shape against the samples, then, when the shape is
// right, its values and its caps. `request` ({path, params}) also holds the answer to what was asked.
export function answerFaults(name, answer, request) {
  const faults = shapeFaults(SHAPES.get(name), answer);
  if (faults.length) return faults;
  const { result } = answer;
  const found = [];
  if (FOCUS.includes(name)) {
    if (bytes(answer) > values.focusBytes) found.push(`the answer has ${bytes(answer)} bytes; the most is ${values.focusBytes}`);
    if (result && rowsIn(result) > values.focusRows) found.push(`the answer has ${rowsIn(result)} rows; the most is ${values.focusRows}`);
    if (result === null && !(answer.gui.unavailable && values.unknown.includes(answer.gui.unavailable.state))) found.push('a null result says why in gui.unavailable');
    if (result && VALUES[name]) found.push(...VALUES[name](answer));
  } else if (name !== 'search') {
    if (bytes(answer) > values.listBytes) found.push(`the answer has ${bytes(answer)} bytes; the most is ${values.listBytes}`);
    found.push(...listFaults(name, answer));
  }
  if (!request || name === 'search') return found;
  const params = request.params || {};
  const id = idOf(request.path);
  if (FOCUS.includes(name) && result) {
    const named = name === 'fileDoc' ? result.id : result.target.id;
    if (named !== id) found.push(`the answer is of ${named}, the request of ${id}`);
  }
  if (GROUPS.includes(name)) {
    if (result.id !== id) found.push(`the answer is of ${result.id}, the request of ${id}`);
    const key = name === 'sourceGroup' ? 'part' : 'group';
    if (result[key] !== params[key]) found.push(`the answer has ${key}=${result[key]}, the request ${key}=${params[key]}`);
  }
  if (values.kinds.includes(name)) {
    if (params.kind !== result.kind) found.push(`the answer has kind=${result.kind}, the request kind=${params.kind}`);
    for (const key of Object.keys(result.query)) {
      const asked = params[key] === undefined ? null : params[key];
      if (result.query[key] !== asked) found.push(`the answer has ${key}=${result.query[key]}, the request ${key}=${asked}`);
    }
  }
  if (GROUPS.includes(name) || values.kinds.includes(name)) {
    const asked = { offset: params.offset === undefined ? 0 : params.offset, limit: params.limit === undefined ? values.page : params.limit };
    for (const [key, value] of Object.entries(asked)) if (result[key] !== value) found.push(`the answer has ${key}=${result[key]}, the request ${key}=${value}`);
  }
  return found;
}

// What is wrong with the launcher `documents` or `changes` of an answer of GET /api/home: its shape, what
// it opens, and its numbers.
export function launcherFaults(entry) {
  const faults = shapeFaults(LAUNCHER, entry);
  if (faults.length) return faults;
  const wanted = values.launchers[entry.key];
  if (!wanted) return [`the launcher ${entry.key} is not one of ${Object.keys(values.launchers).join(', ')}`];
  if (!same(entry.opens, wanted.opens) || !same(entry.ofOpens, wanted.ofOpens)) faults.push(`the launcher ${entry.key} opens ${JSON.stringify([entry.opens, entry.ofOpens])}; the contract says ${JSON.stringify([wanted.opens, wanted.ofOpens])}`);
  if (entry.unknown !== null) {
    if (entry.key !== 'documents' || !values.unknown.includes(entry.unknown)) faults.push(`unknown=${entry.unknown}: only the documents launcher can be without its numbers`);
    if (entry.number !== null || entry.of !== null) faults.push('a launcher without its numbers has number and of null');
  } else {
    if (!count(entry.number)) faults.push(`number=${entry.number} is not a count`);
    if (entry.of !== null && !(count(entry.of) && entry.number <= entry.of)) faults.push(`number=${entry.number} of=${entry.of}`);
  }
  return faults;
}

// The answer as the page gets it: reading a field that no sample of the route has is reported to
// `report` (a sentence) and throws. What the page does with the fields that exist is its own business.
export function strict(name, answer, report = () => {}) {
  const route = CONTRACT.routes[name];
  return strictOf(SHAPES.get(name), answer,
    (field) => `the page read ${field} of ${route.path}${route.kind ? `?kind=${route.kind}` : ''}: no sample of ${FILE} has that field`, report);
}
