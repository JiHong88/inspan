// The Focus routes' contract (focus-contract.json) for the page's tests: its samples to build answers
// from, the shared folder-group cases, and the checks every request and every answer of a stand-in
// server goes through. The same file is held against the real routes by tests/test_gui_focus.py
// (ContractTests), so neither side can leave it without a test failing.
//
// Both routes are GET. An answer is held to the shape of the route's samples (a field, a JSON type or a
// null no sample shows is a fault) and to what the contract says of its values: the lists of
// `values`, the order of the groups and of the rows, the caps, and the sums that make the numbers true.
import { readFileSync } from 'node:fs';
import { shapeFaults, shapeOf, strictOf } from './contract-shape.mjs';

export const CONTRACT = JSON.parse(readFileSync(new URL('./focus-contract.json', import.meta.url), 'utf8'));
const FILE = 'focus-contract.json';
const ID = '[A-Za-z0-9_-]{3,80}';
const ROUTES = Object.entries(CONTRACT.routes).map(([name, route]) => ({ name, ...route,
  match: new RegExp(`^${route.path.replace('{id}', `(${ID})`)}$`) }));
const SHAPES = new Map(ROUTES.map((route) => [route.name, shapeOf(Object.values(route.samples), route.opaque)]));

// The route a request belongs to ('node', 'group'), or null when the contract names none for that path
// and method.
export function routeOf(path, method = 'GET') {
  const found = method === 'GET' && ROUTES.find((route) => route.match.test(path));
  return found ? found.name : null;
}

// The Node ID in the path of a request of either route, or null.
export function idOf(path) {
  for (const route of ROUTES) {
    const found = route.match.exec(path);
    if (found) return found[1];
  }
  return null;
}

// A copy of one sample: sample('node', 'a Node that nothing touches').
export function sample(route, name) {
  const found = CONTRACT.routes[route].samples[name];
  if (!found) throw new Error(`${FILE} has no sample "${name}" of ${route}`);
  return structuredClone(found);
}

// A copy of one error sample, {status, body}: errorSample('a Node the model does not have').
export function errorSample(name) {
  const found = CONTRACT.errors[name];
  if (!found) throw new Error(`${FILE} has no error "${name}"`);
  return structuredClone(found);
}

// The folder-group cases, each {name, max, items, groups}: what the server's folder_groups and the
// page's groups.mjs must both make of `items` (bindings {path, status}) with at most `max` rows.
export function folderCases() {
  const { cases, items } = CONTRACT.folders;
  return cases.map((entry) => structuredClone({ ...entry, items: typeof entry.items === 'string' ? items[entry.items] : entry.items }));
}

// Strings in the order of the contract: by Unicode code point (not by UTF-16 code unit, which is what
// `<` and Array.prototype.sort use).
export function byCodePoint(a, b) {
  const left = [...a];
  const right = [...b];
  for (let i = 0; i < left.length && i < right.length; i += 1) {
    const difference = left[i].codePointAt(0) - right[i].codePointAt(0);
    if (difference) return difference;
  }
  return left.length - right.length;
}

const count = (value) => Number.isInteger(value) && value >= 0;
// Whether the list of strings `a` comes before the list `b` (the first part that differs decides).
const before = (a, b) => (a.map((part, i) => byCodePoint(part, b[i])).find((difference) => difference) || 0) < 0;

// What is wrong with a request, as a list of sentences: a path or a method the contract does not name,
// an argument the route does not take, a required argument that is missing, or a value outside the ones
// the contract lists. Numbers are numbers here (the page's api module writes the query string).
export function requestFaults(path, params, { method = 'GET' } = {}) {
  const name = routeOf(path, method);
  if (!name) return [`${method === 'GET' ? '' : `${method} `}${path} is no route of ${FILE}`];
  const { values } = CONTRACT;
  const { accepted, required } = CONTRACT.routes[name].arguments;
  const given = params || {};
  const faults = Object.keys(given).filter((key) => !accepted.includes(key)).map((key) => `${path} does not take "${key}"`);
  for (const key of required) if (given[key] === undefined) faults.push(`${path} needs "${key}"`);
  if (name !== 'group') return faults;
  if (given.side !== undefined && !values.sides.includes(given.side)) faults.push(`side=${given.side} is not one of ${values.sides.join(', ')}`);
  else if (given.side !== undefined && given.group !== undefined && !values.groups[given.side].includes(given.group)) {
    faults.push(`group=${given.group} is not one of ${values.groups[given.side].join(', ')}`);
  }
  if (given.limit !== undefined && !(Number.isInteger(given.limit) && given.limit >= 1 && given.limit <= values.page)) faults.push(`limit=${given.limit} is not 1..${values.page}`);
  if (given.offset !== undefined && !count(given.offset)) faults.push(`offset=${given.offset} is not a count`);
  return faults;
}

// The kind of a group by its key: the code relations are groups of files, every other key one of Nodes.
const kindOf = (key) => (CONTRACT.values.codeRelations.includes(key) ? 'files' : 'nodes');

// The rows of Nodes of one group (of either route): values of the lists, the layer and the Edge type
// the group's key allows, a key or type within `values.keyChars`, and the order of the contract.
function rowFaults(rows, key, where) {
  const { values } = CONTRACT;
  const faults = [];
  const rank = (row) => [String(values.statuses.indexOf(row.status)), row.key, row.id, row.type];
  rows.forEach((row, index) => {
    const at = `${where}[${index}]`;
    if (!values.statuses.includes(row.status)) faults.push(`${at}.status=${row.status} is not one of ${values.statuses.join(', ')}`);
    if (!values.layers.includes(row.layer)) faults.push(`${at}.layer=${row.layer} is not a layer`);
    if (!values.edgeTypes.includes(row.type)) faults.push(`${at}.type=${row.type} is not an Edge type`);
    if (key === 'related_to' ? row.type !== 'related_to' : row.type === 'related_to' || row.layer !== key) faults.push(`${at} (${row.layer}, ${row.type}) is not a row of group ${key}`);
    if ([...row.key].length > values.keyChars) faults.push(`${at}.key has more than ${values.keyChars} characters`);
    // A key that was cut does not say where its row belongs: the server orders by the whole key.
    const whole = index && ![rows[index - 1].key, row.key].some((text) => [...text].length === values.keyChars && text.endsWith(values.ellipsis));
    if (whole && before(rank(row), rank(rows[index - 1]))) faults.push(`${at} is before ${where}[${index - 1}] in the order of the contract`);
  });
  return faults;
}

// One group of the first answer: its kind and the fields of that kind, its counts, its line and its rows.
function groupFaults(group, where, cut) {
  const { values } = CONTRACT;
  const faults = [];
  const most = cut ? cut.rows : values.rows;
  const chars = cut ? cut.chars : null;
  const fields = { nodes: ['types', 'review', 'rows'], files: ['files', 'folders'] };
  if (group.kind !== kindOf(group.key)) return [`${where} (${group.key}) is of kind ${group.kind}; its key says ${kindOf(group.key)}`];
  for (const kind of values.kinds) {
    for (const field of fields[kind]) if ((kind === group.kind) !== (field in group)) faults.push(`${where} of kind ${group.kind} ${kind === group.kind ? 'lacks' : 'has'} "${field}"`);
  }
  if (faults.length) return faults;
  if (group.total < 1) faults.push(`${where} has no row; a group without rows is not listed`);
  if (group.total !== group.confirmed + group.suggested) faults.push(`${where}.total is not confirmed + suggested`);
  if (group.line !== (group.confirmed > 0 ? 'solid' : 'dotted')) faults.push(`${where}.line=${group.line} does not say whether a row is confirmed`);
  if (group.kind === 'nodes') {
    const sum = Object.values(group.types).reduce((a, b) => a + b, 0);
    for (const [type, n] of Object.entries(group.types)) if (!values.edgeTypes.includes(type) || !(Number.isInteger(n) && n > 0)) faults.push(`${where}.types.${type}=${n} is not a count of an Edge type`);
    if (sum !== group.total) faults.push(`${where}.types sum to ${sum}, not to total ${group.total}`);
    if (group.review !== group.suggested) faults.push(`${where}.review is not the number of suggested Edges`);
    if (group.rows.length !== Math.min(most, group.total)) faults.push(`${where} has ${group.rows.length} rows; it should have ${Math.min(most, group.total)}`);
    faults.push(...rowFaults(group.rows, group.key, `${where}.rows`));
    for (const row of group.rows) if (chars !== null && [...row.title].length > chars) faults.push(`${where} has a title of more than ${chars} characters`);
    return faults;
  }
  if (group.files < 1 || group.files > group.total) faults.push(`${where}.files=${group.files} is not 1..total`);
  if (group.folders.length > most) faults.push(`${where} has ${group.folders.length} folder rows; the most is ${most}`);
  if (most > 0) {
    for (const field of ['files', 'confirmed', 'suggested']) {
      const sum = group.folders.reduce((a, row) => a + row[field], 0);
      if (sum !== group[field]) faults.push(`${where}.folders hold ${sum} ${field}, not the group's ${group[field]}`);
    }
  }
  for (const row of group.folders) {
    if (row.files < 1 || (row.rest && row.files < 2)) faults.push(`${where} has a folder row of ${row.files} files`);
    if (chars !== null && [...row.path].length > chars) faults.push(`${where} has a path of more than ${chars} characters`);
  }
  return faults;
}

// What the contract says of the values of GET /api/focus/node/{id}.
function nodeFaults(answer) {
  const { result } = answer;
  const { values } = CONTRACT;
  const faults = [];
  const { target, verdict, cut } = result;
  if (!values.layers.includes(target.layer)) faults.push(`target.layer=${target.layer} is not a layer`);
  if (!values.lifecycles.includes(target.lifecycle)) faults.push(`target.lifecycle=${target.lifecycle} is not one of ${values.lifecycles.join(', ')}`);
  for (const field of ['key', 'type']) if ([...target[field]].length > values.keyChars) faults.push(`target.${field} has more than ${values.keyChars} characters`);
  if (Object.keys(verdict.bindings).join() !== values.verdictRelations.join()) faults.push(`verdict.bindings is not ${values.verdictRelations.join(', ')} in this order`);
  if (verdict.missing.join() !== values.expectations.filter((name) => verdict.missing.includes(name)).join()) faults.push(`verdict.missing=${verdict.missing.join()} is not a part of ${values.expectations.join(', ')} in this order`);
  for (const name of verdict.missing) if (verdict.expects[name] !== true) faults.push(`verdict.missing has "${name}", which verdict.expects does not expect`);
  if (verdict.isolated && verdict.suggestedOnly) faults.push('verdict is both isolated and suggestedOnly');
  if (cut && !(count(cut.rows) && cut.rows <= values.rows && (cut.chars === null || values.cutChars.includes(cut.chars)) && (cut.rows < values.rows || cut.chars !== null) && (cut.rows > 0 || cut.chars === null))) {
    faults.push(`cut=${JSON.stringify(cut)} is not a step of the contract`);
  }
  let review = 0;
  let edges = 0;
  for (const side of values.sides) {
    const keys = result[side].map((group) => group.key);
    const order = values.groups[side].filter((key) => keys.includes(key));
    if (keys.join() !== order.join()) faults.push(`the groups of ${side} are ${keys.join(', ')}: not groups of that side, each once, in the order of the contract`);
    result[side].forEach((group, index) => {
      faults.push(...groupFaults(group, `${side}[${index}]`, cut));
      if (group.kind === 'nodes') {
        review += group.review;
        edges += group.total;
      }
    });
  }
  if (result.review.address !== values.addresses.review.replace('{id}', target.id)) faults.push(`review.address=${result.review.address} is not the Review address of the Node`);
  if (result.review.suggested !== review) faults.push(`review.suggested=${result.review.suggested} is not the sum of the groups' review (${review})`);
  if (verdict.isolated && edges) faults.push('verdict.isolated is true of a Node that has rows');
  for (const relation of values.verdictRelations) {
    const group = result.down.find((entry) => entry.key === relation) || { confirmed: 0, suggested: 0 };
    for (const status of values.statuses) if (verdict.bindings[relation][status] !== group[status]) faults.push(`verdict.bindings.${relation}.${status} is not the count of the group ${relation}`);
  }
  const bytes = Buffer.byteLength(JSON.stringify(answer), 'utf8');
  if (bytes > values.bytes) faults.push(`the answer has ${bytes} bytes; the most is ${values.bytes}`);
  return faults;
}

// What the contract says of the values of GET /api/focus/node/{id}/group.
function pageFaults(answer) {
  const { result } = answer;
  const { values } = CONTRACT;
  const faults = [];
  const bytes = Buffer.byteLength(JSON.stringify(answer), 'utf8');
  if (bytes > values.listBytes) faults.push(`the page has ${bytes} bytes; the most is ${values.listBytes}`);
  const { cut } = result;
  if (cut !== null && !(Object.keys(cut).join() === 'chars' && values.cutChars.includes(cut.chars))) faults.push(`cut=${JSON.stringify(cut)} is not a step of the contract`);
  if (!values.sides.includes(result.side) || !values.groups[result.side].includes(result.group)) return [`${result.side}/${result.group} is not a group of the contract`];
  if (result.kind !== kindOf(result.group)) return [`group ${result.group} is of kind ${result.kind}; its key says ${kindOf(result.group)}`];
  const field = result.kind === 'nodes' ? 'rows' : 'files';
  const other = result.kind === 'nodes' ? 'files' : 'rows';
  if (!(field in result) || other in result) return [`an answer of kind ${result.kind} has "${field}" and not "${other}"`];
  if (!(result.limit >= 1 && result.limit <= values.page)) faults.push(`limit=${result.limit} is not 1..${values.page}`);
  const expected = Math.max(0, Math.min(result.limit, result.total - result.offset));
  if (result[field].length !== expected) faults.push(`${result[field].length} rows from ${result.offset} of ${result.total} with limit ${result.limit}: it should be ${expected}`);
  if (result.kind === 'nodes') {
    if (cut) for (const [index, row] of result.rows.entries()) if ([...row.title].length > cut.chars) faults.push(`rows[${index}].title has more than ${cut.chars} characters`);
    return [...faults, ...rowFaults(result.rows, result.group, 'rows')];
  }
  // A row is one binding: after the status, the path, the unit (the whole file first) and the Artifact, its
  // nodePath decides (the whole Node first). A whole nodePath starts with `/`; one that was cut starts
  // with the mark and does not say where its row belongs (the server orders by the whole one). On a page
  // whose texts were cut only the status is in order: the path and the unit were cut too.
  const rank = (row) => [String(values.statuses.indexOf(row.status)), row.path, row.unit === null ? '' : `1${row.unit}`, row.id,
    row.nodePath === null ? '' : `1${row.nodePath}`];
  const cutOne = (row) => row.nodePath !== null && row.nodePath.startsWith(values.ellipsis);
  result.files.forEach((row, index) => {
    if (row.relation !== result.group) faults.push(`files[${index}].relation=${row.relation} is not the group ${result.group}`);
    if (!values.statuses.includes(row.status)) faults.push(`files[${index}].status=${row.status} is not one of ${values.statuses.join(', ')}`);
    if (row.condition !== null && !values.conditions.includes(row.condition)) faults.push(`files[${index}].condition=${row.condition} is not one of ${values.conditions.join(', ')}`);
    if (row.nodePath !== null) {
      const length = [...row.nodePath].length;
      if (length > values.nodePathChars) faults.push(`files[${index}].nodePath has more than ${values.nodePathChars} characters`);
      else if (!row.nodePath.startsWith('/') && !(cutOne(row) && (length === values.nodePathChars || (cut && length === cut.chars)))) {
        faults.push(`files[${index}].nodePath=${row.nodePath} is neither a pointer into the Node nor the end of one that was cut`);
      }
    }
    if (cut) for (const field of ['path', 'unit', 'nodePath']) if (row[field] !== null && [...row[field]].length > cut.chars) faults.push(`files[${index}].${field} has more than ${cut.chars} characters`);
    const parts = cut ? 1 : index && [result.files[index - 1], row].some(cutOne) ? 4 : 5;
    if (index && before(rank(row).slice(0, parts), rank(result.files[index - 1]).slice(0, parts))) faults.push(`files[${index}] is before files[${index - 1}] in the order of the contract`);
  });
  return faults;
}

// What is wrong with an answer of a route: first its shape against the samples, then, when the shape
// is right, its values. `request` ({path, params}) also holds an answer of the group route to what was
// asked (the Node, the side, the group, the offset and the limit, with their defaults).
export function answerFaults(name, answer, request) {
  const faults = shapeFaults(SHAPES.get(name), answer);
  if (faults.length) return faults;
  if (name === 'node') {
    const asked = request ? idOf(request.path) : answer.result.target.id;
    return [...(asked === answer.result.target.id ? [] : [`the answer is of ${answer.result.target.id}, the request of ${asked}`]), ...nodeFaults(answer)];
  }
  const found = pageFaults(answer);
  if (!request) return found;
  const params = request.params || {};
  const asked = { id: idOf(request.path), side: params.side, group: params.group, offset: params.offset === undefined ? 0 : params.offset,
    limit: params.limit === undefined ? CONTRACT.values.page : params.limit };
  for (const [key, value] of Object.entries(asked)) if (answer.result[key] !== value) found.push(`the answer has ${key}=${answer.result[key]}, the request ${key}=${value}`);
  return found;
}

// The answer as the page gets it: reading a field that no sample of the route has is reported to
// `report` (a sentence) and throws. What the page does with the fields that exist is its own business.
export function strict(name, answer, report = () => {}) {
  return strictOf(SHAPES.get(name), answer,
    (field) => `the page read ${field} of ${CONTRACT.routes[name].path}: no sample of ${FILE} has that field`, report);
}
