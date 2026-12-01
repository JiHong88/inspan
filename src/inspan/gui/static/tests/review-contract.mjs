// The review routes' contract (review-contract.json) for the page's tests: its samples to build answers
// from, and the checks every request and every answer of a stand-in server goes through. The same file
// is held against the real routes by tests/test_gui_review.py and tests/test_gui_review_sessions.py
// (ContractTests), so neither side can leave it without a test failing.
//
// A route is a path and a method (GET when the file names none). A POST route has sample bodies
// (`request.samples`); `answer` names the route whose samples its answer follows.
import { readFileSync } from 'node:fs';
import { shapeFaults, shapeOf, strictOf } from './contract-shape.mjs';
import { reachArgumentFaults } from './lens-contract.mjs';

export const CONTRACT = JSON.parse(readFileSync(new URL('./review-contract.json', import.meta.url), 'utf8'));
const FILE = 'review-contract.json';
const ROUTES = Object.entries(CONTRACT.routes).map(([name, route]) => ({ name, ...route, method: route.method || 'GET',
  match: new RegExp(`^${route.path.replace('{id}', '[A-Za-z0-9_-]{3,80}')}$`) }));
// The route whose samples say what `name` answers: itself, or the one its `answer` names.
const answering = (name) => CONTRACT.routes[CONTRACT.routes[name].answer || name];

const SHAPES = new Map(ROUTES.map((route) => [route.name, shapeOf(Object.values(answering(route.name).samples), answering(route.name).opaque)]));
const BODIES = new Map(ROUTES.filter((route) => route.request).map((route) => [route.name, shapeOf(Object.values(route.request.samples), [])]));
// The error bodies that carry more than a code and a message, by code: {REVIEW_BLOCKED: shape, ...}.
const ERRORS = new Map();
for (const { body } of Object.values(CONTRACT.errors)) {
  const { code } = body.error;
  ERRORS.set(code, [...(ERRORS.get(code) || []), body]);
}
for (const [code, bodies] of ERRORS) ERRORS.set(code, shapeOf(bodies, []));

// The route a request belongs to ('find', 'summary', 'edge', 'sessions', 'session', 'prepare', 'abandon',
// 'defers'), or null when the contract names none for that path and method.
export function routeOf(path, method = 'GET') {
  const found = ROUTES.find((route) => route.method === method && route.match.test(path));
  return found ? found.name : null;
}

// A copy of one sample: sample('find', 'a page of the queue'). A route that answers as another one
// (`answer`) has that one's samples: sample('prepare', 'an open batch that needs an approval').
export function sample(route, name) {
  const found = answering(route).samples[name];
  if (!found) throw new Error(`${FILE} has no sample "${name}" of ${route}`);
  return structuredClone(found);
}

// A copy of one sample body of a POST route: body('prepare', 'a batch of three decisions').
export function body(route, name) {
  const found = (CONTRACT.routes[route].request || { samples: {} }).samples[name];
  if (found === undefined) throw new Error(`${FILE} has no body "${name}" of ${route}`);
  return structuredClone(found);
}

// A copy of one error sample, {status, body}: errorSample('decisions that cannot be prepared').
export function errorSample(name) {
  const found = CONTRACT.errors[name];
  if (!found) throw new Error(`${FILE} has no error "${name}"`);
  return structuredClone(found);
}

// What is wrong with a request, as a list of sentences: a path (with its method) the contract does not
// name, an argument the route does not take, a value outside the ones the contract lists, or, for a
// POST, a body that is not of the shape and within the limits of the contract (`bodyFaults`).
export function requestFaults(path, params, { method = 'GET', body: sent } = {}) {
  const name = routeOf(path, method);
  if (!name) return [`${method === 'GET' ? '' : `${method} `}${path} is no route of ${FILE}`];
  const { values } = CONTRACT;
  const given = Object.keys(params || {});
  if (method !== 'GET') return [...(given.length ? [`${method} ${path} takes no arguments`] : []), ...bodyFaults(name, sent)];
  if (name === 'sessions') {
    const faults = given.filter((key) => !CONTRACT.routes.sessions.arguments.accepted.includes(key)).map((key) => `${path} does not take "${key}"`);
    if (params && params.limit !== undefined && !(Number.isInteger(params.limit) && params.limit >= 0 && params.limit <= values.sessionPage)) faults.push(`limit=${params.limit} is not 0..${values.sessionPage}`);
    if (params && params.offset !== undefined && !(Number.isInteger(params.offset) && params.offset >= 0)) faults.push(`offset=${params.offset} is not a count`);
    return faults;
  }
  if (name !== 'find') return given.length ? [`${path} takes no arguments`] : [];
  const faults = Object.keys(params || {}).filter((key) => !CONTRACT.routes.find.arguments.accepted.includes(key))
    .map((key) => `${path} does not take "${key}"`);
  // `reach` is given alone, in the form lens-contract.json holds (`arguments.alone` names the same arguments).
  if (params && params.reach !== undefined) faults.push(...reachArgumentFaults(params));
  const within = (key, list) => { if (params[key] !== undefined && !list.includes(params[key])) faults.push(`${key}=${params[key]} is not one of ${list.join(', ')}`); };
  if (!params || params.kind === undefined) faults.push(`${path} needs "kind"`);
  else {
    within('kind', values.kinds);
    within('view', values.views);
    within('type', values.edgeTypes);
    if (params.limit !== undefined && !(Number.isInteger(params.limit) && params.limit >= 0 && params.limit <= values.page)) faults.push(`limit=${params.limit} is not 0..${values.page}`);
    if (params.offset !== undefined && !(Number.isInteger(params.offset) && params.offset >= 0)) faults.push(`offset=${params.offset} is not a count`);
  }
  return faults;
}

// What is wrong with an answer of a route (the shape of its samples, or of the route its `answer` names).
export function answerFaults(name, answer) {
  return shapeFaults(SHAPES.get(name), answer);
}

// What is wrong with the body of a POST: a field or a type no sample body has, a missing field every
// sample body has, a value outside the contract's lists, or a count or a length over its limits.
export function bodyFaults(name, sent) {
  const shape = BODIES.get(name);
  if (!shape) return [`${name} takes no body`];
  if (sent === null || typeof sent !== 'object' || Array.isArray(sent)) return [`the body of ${name} is not an object`];
  const { values } = CONTRACT;
  const faults = shapeFaults(shape, sent).map((fault) => `the body of ${name}: ${fault}`);
  const rows = (list, most, what) => {
    if (!Array.isArray(list)) return [];
    if (list.length < 1 || list.length > most) faults.push(`the body of ${name} has ${list.length} ${what}; it takes 1..${most}`);
    return list.filter((item) => item && typeof item === 'object');
  };
  const each = (item, key, list) => {
    if (!list.includes(item[key])) faults.push(`${key}=${item[key]} is not one of ${list.join(', ')}`);
    if (!(Number.isInteger(item.revision) && item.revision >= 1)) faults.push(`revision=${item.revision} is not a revision`);
    if (typeof item.note === 'string' && [...item.note].length > values.noteChars) faults.push(`a note of ${[...item.note].length} characters is over ${values.noteChars}`);
  };
  if (name === 'prepare') for (const item of rows(sent.decisions, values.batchMax, 'decisions')) each(item, 'decision', values.decisions);
  if (name === 'defers') for (const item of rows(sent.items, values.deferMax, 'items')) each(item, 'action', values.deferActions);
  return faults;
}

// What is wrong with an error object ({code, message, ...}) of a code whose body carries more than
// those two: held against the error samples of that code. A code the contract has no sample of is
// not looked at (the plain {code, message} errors).
export function errorFaults(error) {
  const shape = error && ERRORS.get(error.code);
  return shape ? shapeFaults(shape, { error }).map((fault) => `the ${error.code} error: ${fault}`) : [];
}

// The answer as the page gets it: reading a field that no sample of the route has is reported to
// `report` (a sentence) and throws. What the page does with the fields that exist is its own business.
export function strict(name, answer, report = () => {}) {
  return strictOf(SHAPES.get(name), answer,
    (field) => `the page read ${field} of ${CONTRACT.routes[name].path}: no sample of ${FILE} has that field`, report);
}
