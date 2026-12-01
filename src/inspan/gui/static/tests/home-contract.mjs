// The contract of GET /api/home and of the lists of GET /api/find (home-contract.json) for the page's
// tests: its samples to build answers from, and the checks every request and every answer of a stand-in
// server goes through. The same file is held against the real routes by tests/test_gui_home.py
// (ContractTests), so neither side can leave it without a test failing.
//
// Both routes are GET. A route of the contract is `home` or a kind of /api/find (`nodes`, `features`,
// `rules`, `files`, `gaps`, `workflows`, `suggested`, `broken`, `ids`); kind `suggested_edges` is the
// review queue and belongs to review-contract.json, kind `reach` (the lists of a ladder) to
// lens-contract.json, which also holds what stage P3 made of `workflows` (this file has the same route). An answer is held to the shape of its route's
// samples (a field, a JSON type or a null no sample shows is a fault) and to what the contract says of
// its values: the lists of `values`, the order of rows, the caps, and the sums that make the numbers true.
import { readFileSync } from 'node:fs';
import { shapeFaults, shapeOf, strictOf } from './contract-shape.mjs';
import { byCodePoint } from './focus-contract.mjs';

export { byCodePoint };
export const CONTRACT = JSON.parse(readFileSync(new URL('./home-contract.json', import.meta.url), 'utf8'));
const FILE = 'home-contract.json';
const HOME = '/api/home';
const FIND = '/api/find';
const NODE_ID = /^[A-Za-z0-9_-]{3,80}$/;
const FILE_ID = /^[A-Za-z0-9_.-]{3,80}$/;
const SHAPES = new Map(Object.entries(CONTRACT.routes).map(([name, route]) => [name, shapeOf(Object.values(route.samples), route.opaque)]));

// The route a request belongs to: 'home', a kind of the lists, or null when the contract names none for
// that path, method and kind.
export function routeOf(path, params = {}, method = 'GET') {
  if (method !== 'GET') return null;
  if (path === HOME) return 'home';
  if (path !== FIND || !params || !CONTRACT.values.kinds.includes(params.kind)) return null;
  return params.kind;
}

// A copy of one sample: sample('nodes', 'the Nodes of one layer').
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

// The cases the page's counts and the server's lists of `ids` are both held to: the items read from the
// figures of the Overview (`cases`). The Nodes of a document's row and of a ChangeSet (`documents`,
// `changes`) are the server's alone (tests/test_gui_home.py).
export const itemCases = () => structuredClone(CONTRACT.items.cases);

const count = (value) => Number.isInteger(value) && value >= 0;
const chars = (text) => [...text].length;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// What is wrong with a request, as a list of sentences: a path, a method or a kind the contract does not
// name, an argument the kind does not take, a required argument that is missing, or a value outside
// the ones the contract lists. Numbers are numbers here (the page's api module writes the query string).
export function requestFaults(path, params, { method = 'GET' } = {}) {
  const given = params || {};
  const name = routeOf(path, given, method);
  if (!name) return [`${method === 'GET' ? '' : `${method} `}${path}${path === FIND ? ` kind=${given.kind}` : ''} is no route of ${FILE}`];
  const { values } = CONTRACT;
  const { accepted, required } = CONTRACT.routes[name].arguments;
  const faults = Object.keys(given).filter((key) => !accepted.includes(key)).map((key) => `${name} does not take "${key}"`);
  for (const key of required) if (given[key] === undefined) faults.push(`${name} needs "${key}"`);
  if (name === 'home') return faults;
  const one = (key, allowed) => {
    if (given[key] !== undefined && !allowed.includes(given[key])) faults.push(`${key}=${given[key]} is not one of ${allowed.join(', ')}`);
  };
  if (name === 'nodes' || name === 'suggested' || name === 'ids') one('row', values.layers);
  if (name === 'nodes' || name === 'suggested') {
    one('col', values.columns);
    if (given.col !== undefined && given.row === undefined) faults.push('col needs row');
  }
  if (name === 'nodes') {
    one('mark', values.marks);
    if (given.mark !== undefined && given.row === undefined) faults.push('mark needs row');
    if (given.col !== undefined && given.mark === undefined) faults.push('col needs mark');
    if (given.mark === 'none' && given.col !== undefined && values.layers.includes(given.col)) faults.push('a layer cell has no none number');
    if (given.mark === 'none' && ['follows', 'deviates', 'consumes'].includes(given.col)) faults.push(`a cell of ${given.col} has no none number`);
  }
  if (name === 'features') one('code', values.codes);
  if (name === 'rules') one('judgement', values.ruleJudgements);
  if (name === 'gaps') one('gap', values.gaps);
  if (name === 'workflows') one('breaks', values.breaks);
  if (name === 'files') {
    one('judgement', values.fileJudgements);
    if (given.rule !== undefined && !NODE_ID.test(given.rule)) faults.push(`rule=${given.rule} is no Node ID`);
  }
  if (name === 'ids') {
    one('item', values.items);
    const own = values.itemArguments[given.item] || { required: [], optional: [] };
    for (const key of ['file', 'row', 'change']) {
      if (given[key] !== undefined && ![...own.required, ...own.optional].includes(key)) faults.push(`item ${given.item} does not take "${key}"`);
    }
    for (const key of own.required) if (given[key] === undefined) faults.push(`item ${given.item} needs "${key}"`);
    if (given.file !== undefined && !FILE_ID.test(given.file)) faults.push(`file=${given.file} is no file ID`);
    if (given.change !== undefined && !NODE_ID.test(given.change)) faults.push(`change=${given.change} is no ChangeSet ID`);
  }
  if (given.limit !== undefined && !(Number.isInteger(given.limit) && given.limit >= 1 && given.limit <= values.page)) faults.push(`limit=${given.limit} is not 1..${values.page}`);
  if (given.offset !== undefined && !count(given.offset)) faults.push(`offset=${given.offset} is not a count`);
  return faults;
}

// What the contract says of the values of GET /api/home.
function homeFaults(answer) {
  const { values } = CONTRACT;
  const { matrix, launchers } = answer.result;
  const faults = [];
  if (!same(matrix.rows.map((row) => row.key), values.rows)) faults.push(`the rows are ${matrix.rows.map((row) => row.key).join(', ')}: not the 8 of the contract in order`);
  if (!same(matrix.columns, values.columns)) faults.push(`the columns are ${matrix.columns.join(', ')}: not the 12 of the contract in order`);
  if (matrix.cells.length !== values.cells) faults.push(`${matrix.cells.length} cells; there are exactly ${values.cells}`);
  if (!same(matrix.excludedTypes, values.excludedTypes)) faults.push(`excludedTypes=${matrix.excludedTypes.join()} is not ${values.excludedTypes.join()}`);
  if (!same(matrix.expects.verifies, values.verifiedLayers)) faults.push(`expects.verifies=${matrix.expects.verifies.join()} is not ${values.verifiedLayers.join()}`);
  if (matrix.expects.implements.some((layer) => !values.layers.includes(layer))) faults.push('expects.implements names something that is no layer');
  if (faults.length) return faults;
  const nodes = new Map();
  matrix.rows.forEach((row) => {
    const layer = row.key !== 'broken';
    nodes.set(row.key, row.nodes);
    if (layer !== (row.nodes !== null) || layer !== (row.bar !== null) || layer === (row.records !== null)) {
      faults.push(`row ${row.key}: a layer row has nodes and bar, the row broken has records, and neither has the other's`);
    } else if (layer && row.bar.confirmed + row.bar.suggested + row.bar.none + row.bar.rest !== row.nodes) {
      faults.push(`row ${row.key}: the four numbers of bar do not add up to nodes (${row.nodes})`);
    }
  });
  matrix.cells.forEach((cell, index) => {
    const row = values.rows[Math.floor(index / values.columns.length)];
    const col = values.columns[index % values.columns.length];
    const at = `cell ${row}/${col}`;
    if (cell.row !== row || cell.col !== col) return faults.push(`cells[${index}] is ${cell.row}/${cell.col}; in row-major order it is ${row}/${col}`);
    const numbers = [cell.confirmed, cell.suggested, cell.none];
    if (row === 'broken') {
      if (numbers.some((n) => n !== null) || cell.review !== null) faults.push(`${at}: a cell of the row broken is neutral`);
      return null;
    }
    if (!count(cell.confirmed) || !count(cell.suggested)) return faults.push(`${at}: confirmed and suggested are counts`);
    const expected = col in matrix.expects && matrix.expects[col].includes(row);
    if (expected !== (cell.none !== null)) faults.push(`${at}: none is ${cell.none}; Core ${expected ? 'expects' : 'does not expect'} ${col} of ${row}`);
    if (expected && cell.confirmed + cell.suggested + cell.none !== nodes.get(row)) faults.push(`${at}: the three numbers do not add up to the row's nodes (${nodes.get(row)})`);
    if (cell.confirmed + cell.suggested > nodes.get(row)) faults.push(`${at}: more Nodes than the row has`);
    if (cell.review !== null) {
      const address = values.addresses.pair.replace('{from}', row).replace('{to}', col);
      if (!values.layers.includes(col)) faults.push(`${at}: only a layer cell has a review entry`);
      else if (!(cell.review.suggested >= 1) || !count(cell.review.related) || cell.review.address !== address) faults.push(`${at}: review=${JSON.stringify(cell.review)} is not {suggested >= 1, related, ${address}}`);
    }
    return null;
  });
  if (!same(launchers.map((entry) => entry.key), values.launchers.map((entry) => entry.key))) {
    return [...faults, `the launchers are ${launchers.map((entry) => entry.key).join(', ')}: not the 7 of the contract in order`];
  }
  launchers.forEach((entry, index) => {
    const { opens, ofOpens } = values.launchers[index];
    if (!same(entry.opens, opens) || !same(entry.ofOpens, ofOpens)) faults.push(`launcher ${entry.key} opens ${JSON.stringify(entry.opens)} and ${JSON.stringify(entry.ofOpens)}; the contract says ${JSON.stringify(opens)} and ${JSON.stringify(ofOpens)}`);
    if ((entry.number === null) !== (entry.unknown !== null)) faults.push(`launcher ${entry.key}: number is null exactly when unknown says why`);
    if (entry.unknown !== null && (entry.key !== 'documents' || !values.unknown.includes(entry.unknown))) faults.push(`launcher ${entry.key}: unknown=${entry.unknown}`);
    if (entry.number !== null && !count(entry.number)) faults.push(`launcher ${entry.key}: number=${entry.number} is no count`);
    if (entry.of !== null && !(count(entry.of) && entry.number !== null && entry.number <= entry.of)) faults.push(`launcher ${entry.key}: of=${entry.of} is not a count the number is within`);
    if ((ofOpens !== null || entry.key === 'documents') ? entry.of === null && entry.number !== null : entry.of !== null) faults.push(`launcher ${entry.key}: of=${entry.of}`);
  });
  const bytes = Buffer.byteLength(JSON.stringify(answer), 'utf8');
  if (bytes > values.homeBytes) faults.push(`the answer has ${bytes} bytes; the most is ${values.homeBytes}`);
  return faults;
}

const WHY = { nodes: ['layer', 'marks', 'edges', 'bindings', 'expected'], features: ['bindings'], rules: ['scope'], files: ['glob', 'bound'], gaps: ['marks'],
  workflows: ['layer', 'breaks'], suggested: ['marks', 'edges', 'bindings'], broken: ['record'], ids: ['item', 'finding', 'source', 'change'] };

// The title a list of this kind and query has.
function titleOf(kind, query) {
  if (kind === 'nodes') return query.col ? 'nodes.cell' : query.mark ? 'nodes.bar' : query.row ? 'nodes.layer' : 'nodes.all';
  if (kind === 'suggested') return query.col ? 'suggested.cell' : query.row ? 'suggested.layer' : 'suggested.all';
  if (kind === 'features') return `features.${query.code || 'all'}`;
  if (kind === 'rules' || kind === 'files') return `${kind}.${query.judgement || 'all'}`;
  if (kind === 'gaps') return `gaps.${query.gap || 'all'}`;
  if (kind === 'ids') return `ids.${query.item}`;
  if (kind === 'workflows') return `workflows.${query.breaks || 'all'}`;
  return `${kind}.all`;
}

// What the contract says of the values of one page of a list.
function listFaults(kind, answer) {
  const { values } = CONTRACT;
  const { result } = answer;
  const faults = [];
  if (result.kind !== kind) return [`the answer is of kind ${result.kind}, not ${kind}`];
  if (!(result.limit >= 1 && result.limit <= values.page)) faults.push(`limit=${result.limit} is not 1..${values.page}`);
  const expected = Math.max(0, Math.min(result.limit, result.total - result.offset));
  if (result.rows.length !== expected) faults.push(`${result.rows.length} rows from ${result.offset} of ${result.total} with limit ${result.limit}: it should be ${expected}`);
  if (result.head.title !== titleOf(kind, result.query) || !values.titles.includes(result.head.title)) faults.push(`head.title=${result.head.title} is not the title of this list (${titleOf(kind, result.query)})`);
  if ((result.head.cli === null) !== (result.head.field === null)) faults.push('head.cli and head.field are null together: a command without the place of its number says nothing');
  if (result.cut !== null && !values.cutChars.includes(result.cut.chars)) faults.push(`cut=${JSON.stringify(result.cut)} is not a step of the contract`);
  const most = result.cut ? result.cut.chars : null;
  const long = (text, limit, where) => {
    if (text !== null && chars(text) > (most === null ? limit : Math.min(most, limit))) faults.push(`${where} has more than ${most === null ? limit : Math.min(most, limit)} characters`);
  };
  // What the list is a list of, where its arguments name that by an ID alone: the Node of `files`, the document of `ids`.
  const { subject } = result.head;
  const wanted = kind === 'files' ? 'node' : kind === 'ids' && result.query.item === 'document' ? 'document' : null;
  if ((subject ? subject.kind : null) !== wanted) faults.push(`head.subject is ${subject ? `of kind ${subject.kind}` : 'null'}; a list of ${result.head.title} has ${wanted ? `a ${wanted}` : 'none'}`);
  else if (wanted === 'node') { // the shape of the samples holds its fields: kind, id, key, title, layer
    if (subject.id !== result.query.rule) faults.push(`head.subject.id=${subject.id} is not the rule asked for (${result.query.rule})`);
    if (!values.layers.includes(subject.layer)) faults.push(`head.subject.layer=${subject.layer} is not a layer`);
    // The key has its own length on a cut page too, as the key of a row: the server never cuts it with the page.
    if (chars(subject.key) > values.keyChars) faults.push(`head.subject.key has more than ${values.keyChars} characters`);
    if (most !== null) long(subject.title, most, 'head.subject.title');
  } else if (wanted === 'document') { // kind, id, path
    if (subject.id !== result.query.file) faults.push(`head.subject.id=${subject.id} is not the file asked for (${result.query.file})`);
    long(subject.path, values.pathChars, 'head.subject.path');
  }
  const whole = (text, limit) => !(chars(text) === limit && text.endsWith(values.ellipsis));
  const rank = kind === 'files' ? (row) => [row.path, row.id] : kind === 'broken' ? (row) => [row.path] : (row) => [row.layer, row.key, row.id];
  result.rows.forEach((row, index) => {
    const at = `rows[${index}]`;
    if (!WHY[kind].includes(row.why.kind)) faults.push(`${at}.why.kind=${row.why.kind} is not one of ${WHY[kind].join(', ')}`);
    const before = index ? result.rows[index - 1] : null;
    const comparable = before && (kind !== 'files' && kind !== 'broken' ? whole(row.key, values.keyChars) && whole(before.key, values.keyChars) : !row.path.startsWith(values.ellipsis) && !before.path.startsWith(values.ellipsis));
    if (comparable) {
      const [a, b] = [rank(before), rank(row)];
      const difference = a.map((part, i) => byCodePoint(part, b[i])).find((d) => d) || 0;
      if (difference > 0) faults.push(`${at} is before rows[${index - 1}] in the order of the contract`);
    }
    if (kind === 'files') {
      if (!values.judgements.includes(row.judgement)) faults.push(`${at}.judgement=${row.judgement} is not one of ${values.judgements.join(', ')}`);
      if (row.condition !== null && !values.conditions.includes(row.condition)) faults.push(`${at}.condition=${row.condition}`);
      if (row.bindings.length !== Math.min(values.bindingsMax, row.bindingTotal)) faults.push(`${at} carries ${row.bindings.length} of ${row.bindingTotal} bindings; it should carry ${Math.min(values.bindingsMax, row.bindingTotal)}`);
      if ((row.why.kind === 'bound') !== (result.query.judgement === 'outside')) faults.push(`${at}.why.kind=${row.why.kind} in a list of judgement ${result.query.judgement}`);
      if (!['outside', null, row.judgement].includes(result.query.judgement)) faults.push(`${at}.judgement=${row.judgement} is not the one asked for`);
      if (row.why.kind === 'glob' && row.why.matched.length !== Math.min(values.matchedMax, row.why.matchedTotal)) faults.push(`${at}.why carries ${row.why.matched.length} of ${row.why.matchedTotal} globs`);
      long(row.path, values.pathChars, `${at}.path`);
      for (const binding of row.bindings) long(binding.unit, values.unitChars, `${at} unit`);
      for (const pattern of row.why.matched || []) long(pattern, values.patternChars, `${at} glob`);
      return;
    }
    if (kind === 'broken') {
      if (!values.entities.includes(row.entity)) faults.push(`${at}.entity=${row.entity}`);
      if (chars(row.id) > values.idChars) faults.push(`${at}.id has more than ${values.idChars} characters`);
      if (row.key !== null && chars(row.key) > values.keyChars) faults.push(`${at}.key has more than ${values.keyChars} characters`);
      return;
    }
    if (!values.layers.includes(row.layer)) faults.push(`${at}.layer=${row.layer} is not a layer`);
    if (!values.lifecycles.includes(row.lifecycle)) faults.push(`${at}.lifecycle=${row.lifecycle} is not one of ${values.lifecycles.join(', ')}`);
    for (const field of ['key', 'type']) if (chars(row[field]) > values.keyChars) faults.push(`${at}.${field} has more than ${values.keyChars} characters`);
    if (most !== null) long(row.title, most, `${at}.title`);
    if (!same(row.marks.missing, values.expectations.filter((name) => row.marks.missing.includes(name)))) faults.push(`${at}.marks.missing=${row.marks.missing.join()} is not a part of ${values.expectations.join(', ')} in this order`);
    if (row.marks.isolated && row.marks.suggestedOnly) faults.push(`${at} is both isolated and suggestedOnly`);
    if (row.why.via && row.why.via.path !== undefined) long(row.why.via.path, values.pathChars, `${at}.why.via.path`);
    const layer = kind === 'features' ? 'L6' : kind === 'workflows' ? 'L1' : ['nodes', 'suggested', 'ids'].includes(kind) ? result.query.row : null;
    if (layer && row.layer !== layer) faults.push(`${at}.layer=${row.layer} in a list of ${layer}`);
    if (kind === 'workflows' && row.why.kind !== (result.query.breaks ? 'breaks' : 'layer')) faults.push(`${at}.why.kind=${row.why.kind} in a list with breaks=${result.query.breaks}`);
    // gap `disputed` (open conflict records name the Node) is no mark a row carries: the server alone holds that rule.
    const connection = kind === 'gaps' && result.query.gap !== 'disputed';
    if (connection && !(row.marks.isolated || row.marks.suggestedOnly || row.marks.missing.length)) faults.push(`${at} has no gap`);
    if (connection && result.query.gap && !({ isolated: row.marks.isolated, suggested_only: row.marks.suggestedOnly, missing: row.marks.missing.length > 0 })[result.query.gap]) faults.push(`${at} has not the gap ${result.query.gap}`);
    if (kind === 'suggested' && row.review.address !== values.addresses.node.replace('{id}', row.id)) faults.push(`${at}.review.address=${row.review.address} is not the Review address of the Node`);
    if (kind === 'rules') {
      const c = row.coverage;
      if (!values.ruleStatuses.includes(row.status)) faults.push(`${at}.status=${row.status}`);
      if (c.judged !== c.follows + c.deviates + c.mixed || c.inScope !== c.judged + c.linked + c.unjudged) faults.push(`${at}.coverage does not add up`);
      if (result.query.judgement === 'deviates' && !(row.why.deviating > 0)) faults.push(`${at} is in the list of deviates and no file deviates from it`);
    }
    if (kind === 'nodes' && result.query.col) {
      const wanted = result.query.mark === 'none' ? 'expected' : values.layers.includes(result.query.col) ? 'edges' : 'bindings';
      if (row.why.kind !== wanted) faults.push(`${at}.why.kind=${row.why.kind}; a row of this cell has ${wanted}`);
      else if (wanted !== 'expected' && (result.query.mark === 'confirmed') !== (row.why.confirmed > 0)) faults.push(`${at}.why counts ${row.why.confirmed} confirmed in a list of mark ${result.query.mark}`);
    }
  });
  const bytes = Buffer.byteLength(JSON.stringify(answer), 'utf8');
  if (bytes > values.listBytes) faults.push(`the answer has ${bytes} bytes; the most is ${values.listBytes}`);
  return faults;
}

// What is wrong with an answer of a route: first its shape against the samples, then, when the shape
// is right, its values. `request` ({path, params}) also holds a list to what was asked (the kind, the
// arguments, the offset and the limit, with their defaults).
export function answerFaults(name, answer, request) {
  const faults = shapeFaults(SHAPES.get(name), answer);
  if (faults.length) return faults;
  if (name === 'home') return homeFaults(answer);
  const found = listFaults(name, answer);
  if (!request) return found;
  const params = request.params || {};
  if (params.kind !== answer.result.kind) found.push(`the answer has kind=${answer.result.kind}, the request kind=${params.kind}`);
  for (const key of Object.keys(answer.result.query)) {
    const asked = params[key] === undefined ? null : params[key];
    if (answer.result.query[key] !== asked) found.push(`the answer has ${key}=${answer.result.query[key]}, the request ${key}=${asked}`);
  }
  const asked = { offset: params.offset === undefined ? 0 : params.offset, limit: params.limit === undefined ? CONTRACT.values.page : params.limit };
  for (const [key, value] of Object.entries(asked)) if (answer.result[key] !== value) found.push(`the answer has ${key}=${answer.result[key]}, the request ${key}=${value}`);
  return found;
}

// The answer as the page gets it: reading a field that no sample of the route has is reported to
// `report` (a sentence) and throws. What the page does with the fields that exist is its own business.
export function strict(name, answer, report = () => {}) {
  return strictOf(SHAPES.get(name), answer,
    (field) => `the page read ${field} of ${CONTRACT.routes[name].path}${name === 'home' ? '' : `?kind=${name}`}: no sample of ${FILE} has that field`, report);
}
