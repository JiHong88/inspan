// The stand-ins the tests of Home and of the lists share (find.mjs): a server that answers GET /api/home
// and GET /api/find as home-contract.json says and holds the page to that contract, and the Connections
// tab mounted on the stand-in DOM the way app.mjs mounts it (the start with Home in it, the lists beside it).
//
// The server's lists are made from its Home answer, so that a number of Home and the `total` of the list
// it opens are one number here as they are on the real server. Every row starts as a copy of a row of a
// contract sample, and every command line is a sample's: the stand-in writes no command of its own. The
// lists of the reach (kind=reach) are lens-standin.mjs's, made from the same reach as the ladders of the
// Node routes; they and the list `workflows` are held to lens-contract.json too. The scope of each rule of
// the lists (rule Focus) is made from its row, so a count of it is the total of the list of files it
// opens; every file of the lists has a screen (file Focus) made from a sample of lens-contract.json. The
// four lists of stage P4 (documents, batches, questions, changes) are ledger-standin.mjs's, made from the
// same Home answer and held to source-contract.json.
import assert from 'node:assert/strict';

import { FindScreen, HomeScreen, KIND_ARGS, findAddress, isFindAddress } from '../find.mjs';
import { FocusScreen } from '../focus.mjs';
import { StatusMonitor } from '../status.mjs';
import { installDom, settled } from './fake-dom.mjs';
import { addressOf, defaultLens, keyboardToCenter } from '../wiring.mjs';
import { RECENT, apiError, entryOf, fakeNav, key, like, partsOf, server as focusServer } from './focus-standin.mjs';
import { CONTRACT, answerFaults, errorSample, requestFaults, routeOf, sample, strict } from './home-contract.mjs';
import * as lens from './lens-contract.mjs';
import { USUAL, isReach, reachAnswer, reachModel, totalsSpec } from './lens-standin.mjs';
import { isLedgerList, ledgerAnswer, ledgerModel } from './ledger-standin.mjs';
import * as source from './source-contract.mjs';

export { RECENT, apiError, key, like };
export const HOME = sample('home', 'a model with code, rules and broken records on a server with a ledger');
export const EMPTY = sample('home', 'an empty model on a server without a ledger');
export const L6_ONLY = sample('home', 'a project whose Config expects code of L6 only, and a ledger that cannot be read');
export const NAMES = { L0: 'Goals', L1: 'Business', L2: 'Product', L3: 'Screens', L4: 'API', L5: 'Architecture', L6: 'Features' };
const { values } = CONTRACT;
const pad = (n) => String(n).padStart(3, '0');
const KEYS = { L0: 'GOAL', L1: 'DOM', L2: 'PRD', L3: 'UX', L4: 'API', L5: 'ARC', L6: 'FEAT' };
const NODE_ROW = sample('nodes', 'every Node, the first page').result.rows[0];
const EDGES = sample('nodes', 'the Nodes of a layer cell').result.rows[0].why;
const BINDINGS = sample('nodes', 'the Nodes of a code cell').result.rows[0].why;
const EXPECTED = sample('nodes', 'the Nodes a cell expects code of and has none').result.rows[0].why;
const RULE_ROW = sample('rules', 'every rule').result.rows[1];
const FILE_ROW = sample('files', 'the files in the scope of a rule').result.rows[0];
const RECORD_ROW = sample('broken', 'the broken records').result.rows[0];
const REVIEW = sample('suggested', 'every Node with suggested connections only').result.rows[0].review;
const FINDING = sample('ids', 'the quality warnings').result.rows[0].why;
// The head of each title that has a command, as a sample of the contract writes it.
const HEADS = {};
for (const route of Object.values(CONTRACT.routes)) {
  for (const answer of Object.values(route.samples)) {
    if (answer.result.head && answer.result.head.cli && !HEADS[answer.result.head.title]) HEADS[answer.result.head.title] = answer.result.head;
  }
}

// A Home answer like the first sample whose layer L6 has 171 Nodes: a list of more than three pages.
export function bigHome() {
  const home = structuredClone(HOME);
  const { matrix } = home.result;
  Object.assign(matrix.rows.find((row) => row.key === 'L6'), { nodes: 171, bar: { confirmed: 150, suggested: 11, none: 9, rest: 1 } });
  Object.assign(matrix.cells.find((cell) => cell.row === 'L6' && cell.col === 'implements'), { confirmed: 120, suggested: 17, none: 34 });
  Object.assign(matrix.cells.find((cell) => cell.row === 'L6' && cell.col === 'verifies'), { confirmed: 60, suggested: 11, none: 100 });
  return home;
}

// One Node row of a list: the `at`th Node of its layer.
export function nodeRow(layer, at, fields = {}) {
  return like(NODE_ROW, { id: `n_${layer.toLowerCase()}_${pad(at)}`, key: `${KEYS[layer]}-${pad(at)}`, title: `Node ${at} of ${layer}`, layer, type: 'requirement', lifecycle: 'approved',
    marks: { isolated: false, suggestedOnly: false, missing: [] }, why: { kind: 'layer' }, ...fields });
}

const sum = (numbers) => numbers.reduce((total, n) => total + n, 0);
const layerRows = (home) => home.result.matrix.rows.filter((row) => row.key !== 'broken');

// The rule Nodes of the model: as many as the `rules` launcher counts; the first `number` of them have a
// file that deviates. The first rule governs more files than a page holds.
function ruleRows(home) {
  const { number, of } = home.result.launchers.find((entry) => entry.key === 'rules');
  return Array.from({ length: of || 0 }, (_, at) => {
    const dev = at < number;
    const c = { follows: at ? 3 : 60, deviates: dev ? 2 : 0, mixed: dev ? 1 : 0, linked: 3, unjudged: 4, boundOutsideScope: 1 };
    const judged = c.follows + c.deviates + c.mixed;
    return like(RULE_ROW, { id: `n_rule_${pad(at)}`, key: `RULE-${pad(at)}`, title: `Rule ${at}`, layer: 'L5', lifecycle: 'approved', marks: { isolated: false, suggestedOnly: false, missing: [] },
      why: { kind: 'scope', patterns: 2, issues: 0, deviating: dev ? 3 : 0 }, status: 'scoped', coverage: { inScope: judged + c.linked + c.unjudged, judged, ...c } });
  });
}

const BOUND = { follows: ['follows'], deviates: ['deviates'], mixed: ['deviates', 'follows'], linked: ['implements'], unjudged: [] };

// The scope of a rule of the model as rule Focus answers it (lens-contract.json), made from its row of the
// list of rules: its counts are the row's coverage, so each opens a list of files whose total is that
// count, and its files that deviate are the first rows of the list of them.
export function ruleAnswer(row) {
  const answer = lens.sample('rule', 'a rule with a file that deviates');
  const c = row.coverage;
  Object.assign(answer.result, { target: { id: row.id, key: row.key, title: row.title, layer: row.layer, type: row.type, lifecycle: row.lifecycle, standing: row.standing || (['approved', 'review'].includes(row.lifecycle) ? 'confirmed' : row.lifecycle) }, status: row.status,
    issues: { total: 0, rows: [] }, coverage: { ...c }, deviates: { total: c.deviates, rows: fileRows('deviates', c.deviates).slice(0, lens.CONTRACT.values.deviatesRows) },
    unjudged: { total: c.unjudged, folders: c.unjudged ? [{ path: 'frontend/src', files: c.unjudged, rest: false }] : [] } });
  answer.result.cli = answer.result.cli.replace(lens.sample('rule', 'a rule with a file that deviates').result.target.id, row.id);
  return answer;
}

// The screen of a file of the lists (file Focus): the first sample of lens-contract.json under the file's ID.
export function fileAnswer(id) {
  const answer = lens.sample('file', 'a file with units, Nodes of two layers and two rules');
  answer.result.target = { id, path: `frontend/src/${id}.ts`, condition: null };
  answer.result.cli = answer.result.cli.replace(lens.sample('file', 'a file with units, Nodes of two layers and two rules').result.target.path, answer.result.target.path);
  return answer;
}

// The workflows of the model: as many as the launcher's `of`; the first `number` of them have a break in
// their downward reach. Each row carries the four numbers of its reach, and the stand-in's reach of that
// workflow (`srv.reaches`) is made from them, so a number of a row is the total of the list it opens.
export function workflowRows(srv) {
  const { number, of } = srv.home.result.launchers.find((entry) => entry.key === 'workflows');
  return Array.from({ length: of || 0 }, (_, at) => {
    const reach = at < number ? { confirmed: 4, suggested: 1 + (at % 2), files: 3, breaks: 1 + (at % 3) } : { confirmed: at % 2 ? 0 : 2, suggested: 0, files: at % 2 ? 0 : 1, breaks: 0 };
    const row = nodeRow('L1', at, { type: 'workflow', reach });
    srv.reaches.set({ id: row.id, key: row.key, title: row.title, layer: row.layer, type: row.type, lifecycle: row.lifecycle, standing: row.standing || (['approved', 'review'].includes(row.lifecycle) ? 'confirmed' : row.lifecycle) }, 'down', totalsSpec(reach));
    return row;
  });
}

// The file rows of one rule and judgement. The first row has more bindings than a row carries and more
// globs than a row names; the second is of a stale file.
function fileRows(judgement, total) {
  const judged = judgement && judgement !== 'outside' ? judgement : 'follows';
  return Array.from({ length: total }, (_, at) => {
    const relations = at ? BOUND[judged] : [...BOUND[judged], ...Array.from({ length: 8 - BOUND[judged].length }, () => 'consumes')];
    const bindings = relations.map((relation, i) => ({ relation, status: i % 2 ? 'suggested' : 'confirmed', unit: i % 3 ? `unit_${at}_${i}` : null }));
    return like(FILE_ROW, { id: `a_file_${pad(at)}`, path: `frontend/src/part${pad(at)}/api/client.ts`, judgement: judged, condition: at === 1 ? 'stale' : null,
      bindings: bindings.slice(0, values.bindingsMax), bindingTotal: bindings.length,
      why: judgement === 'outside' ? { kind: 'bound' } : { kind: 'glob', matched: at ? ['frontend/src/**/api/**'] : ['frontend/src/**/api/**', 'frontend/**/*.ts', '**/client.ts'], matchedTotal: at ? 1 : 5 } });
  });
}

// What the stand-in's model answers for one list: {head, rows}, or an error of the contract thrown.
function listOf(srv, kind, query) {
  const { matrix, launchers } = srv.home.result;
  const launcher = (name) => launchers.find((entry) => entry.key === name);
  const fail = (name) => {
    const { status, body } = errorSample(name);
    throw apiError(body.error.code, body.error.message, status);
  };
  const head = (title, fields = {}) => ({ ...(HEADS[title] ? structuredClone(HEADS[title]) : { title, cli: null, field: null }), subject: null, ...fields });
  if (kind === 'nodes' || kind === 'suggested') {
    const mark = kind === 'suggested' ? 'suggested' : query.mark;
    const review = (row, at) => (kind === 'suggested' ? { ...row, review: like(REVIEW, { address: values.addresses.node.replace('{id}', row.id), suggested: at % 2 ? 0 : 2 }) } : row);
    const marks = { isolated: mark === 'none' && !query.col, suggestedOnly: mark === 'suggested', missing: [] };
    if (query.col) {
      const total = matrix.cells.find((cell) => cell.row === query.row && cell.col === query.col)[mark];
      if (total === null) fail('a none number the cell does not have');
      const status = mark === 'confirmed' ? 'confirmed' : 'suggested';
      const why = mark === 'none' ? like(EXPECTED, { relation: query.col, conditioned: 0 }) : values.layers.includes(query.col)
        ? like(EDGES, { confirmed: mark === 'confirmed' ? 2 : 0, suggested: 1, via: like(EDGES.via, { status }) })
        : like(BINDINGS, { relation: query.col, confirmed: mark === 'confirmed' ? 3 : 0, suggested: 1, conditioned: 1, via: like(BINDINGS.via, { status }) });
      return { head: head(`${kind}.cell`), rows: Array.from({ length: total }, (_, at) => review(nodeRow(query.row, at, { marks, why: structuredClone(why) }), at)) };
    }
    const layers = layerRows(srv.home).filter((row) => !query.row || row.key === query.row);
    const rows = layers.flatMap((row) => Array.from({ length: mark ? row.bar[mark] : row.nodes }, (_, at) => review(nodeRow(row.key, at, mark ? { marks, why: { kind: 'marks' } } : {}), at)));
    const title = kind === 'suggested' ? (query.row ? 'suggested.layer' : 'suggested.all') : query.mark ? 'nodes.bar' : query.row ? 'nodes.layer' : 'nodes.all';
    const made = head(title);
    if (made.cli && query.row) made.cli = made.cli.replace(/--layer L[0-6]/, `--layer ${query.row}`);
    return { head: made, rows };
  }
  if (kind === 'features') {
    const { number, of } = launcher('features');
    const total = query.code === 'unconfirmed' ? number : query.code === 'confirmed' ? of - number : of;
    const without = like(BINDINGS, { relation: 'implements', confirmed: 0, suggested: 0, conditioned: 0, via: null });
    return { head: head(`features.${query.code || 'all'}`), rows: Array.from({ length: total }, (_, at) => nodeRow('L6', at, { type: 'feature_spec',
      why: query.code === 'confirmed' ? structuredClone(BINDINGS) : without, marks: { isolated: false, suggestedOnly: false, missing: query.code === 'confirmed' ? [] : ['implements'] } })) };
  }
  if (kind === 'workflows') return { head: head(`workflows.${query.breaks || 'all'}`), rows: workflowRows(srv).filter((row) => !query.breaks || (row.reach.breaks > 0) === (query.breaks === 'some'))
    .map((row) => ({ ...row, why: { kind: query.breaks ? 'breaks' : 'layer' } })) };
  if (kind === 'gaps') {
    const all = launcher('gaps').number;
    const isolated = Math.min(all, sum(layerRows(srv.home).map((row) => row.bar.none)));
    const suggested = Math.min(all - isolated, sum(layerRows(srv.home).map((row) => row.bar.suggested)));
    const gapOf = (at) => (at < isolated ? 'isolated' : at < isolated + suggested ? 'suggested_only' : 'missing');
    const rows = Array.from({ length: all }, (_, at) => nodeRow('L2', at, { why: { kind: 'marks' },
      marks: { isolated: gapOf(at) === 'isolated', suggestedOnly: gapOf(at) === 'suggested_only', missing: gapOf(at) === 'missing' ? ['implements', 'verifies'] : [] } }));
    return { head: head(`gaps.${query.gap || 'all'}`), rows: rows.filter((_, at) => !query.gap || gapOf(at) === query.gap) };
  }
  if (kind === 'rules') return { head: head(`rules.${query.judgement || 'all'}`), rows: ruleRows(srv.home).filter((row) => !query.judgement || row.why.deviating > 0) };
  if (kind === 'files') {
    const rule = ruleRows(srv.home).find((row) => row.id === query.rule);
    if (!rule) fail('a rule the model does not have');
    const field = query.judgement === 'outside' ? 'boundOutsideScope' : query.judgement || 'inScope';
    const made = head(`files.${query.judgement || 'all'}`, { field: `coverage.${field}`, subject: { kind: 'node', id: rule.id, key: rule.key, title: rule.title, layer: rule.layer } });
    made.cli = HEADS['files.all'].cli.replace(sample('files', 'the files in the scope of a rule').result.query.rule, rule.id);
    return { head: made, rows: fileRows(query.judgement, rule.coverage[field]) };
  }
  if (kind === 'broken') {
    return { head: head('broken.all'), rows: Array.from({ length: launcher('broken').number }, (_, at) => like(RECORD_ROW, { id: `e_bad_${pad(at)}`, path: `model/edges/e_bad_${pad(at)}.json`,
      entity: at % 2 ? 'node' : 'edge', key: at % 2 ? `API-${pad(at)}` : null, layer: at % 2 ? 'L4' : null, why: { kind: 'record', errors: at + 1 } })) };
  }
  const { item } = query;
  if (item === 'document') {
    const file = srv.documents.get(query.file);
    if (!file) throw apiError('NOT_FOUND', `unknown file ${query.file}`, 404);
    const rows = values.layers.filter((layer) => !query.row || layer === query.row)
      .flatMap((layer) => Array.from({ length: file.nodes[layer] || 0 }, (_, at) => nodeRow(layer, at, { why: { kind: 'source', exact: at % 2 === 0 } })));
    return { head: head('ids.document', { subject: { kind: 'document', id: query.file, path: file.path } }), rows };
  }
  if (item === 'change') {
    if (!srv.changes.has(query.change)) fail('a ChangeSet the store does not have');
    return { head: head('ids.change'), rows: Array.from({ length: srv.changes.get(query.change) }, (_, at) => nodeRow('L6', at, { why: { kind: 'change', trigger: at === 0 } })) };
  }
  const finding = item === 'quality' || item === 'findings';
  const made = item === 'findings' ? { ...structuredClone(HEADS['ids.quality']), title: 'ids.findings', field: 'findings', subject: null } : head(`ids.${item}`);
  return { head: made, rows: Array.from({ length: srv.items[item] }, (_, at) => nodeRow('L3', at,
    { why: finding ? like(FINDING, { rule: at % 2 ? 'node.unknown_type' : 'node.suggested_only', nodes: at % 2 ? 2 : 1 }) : { kind: 'item' } })) };
}

// A server that answers Home and the lists. Every request and every answer goes through the contract: a
// path, an argument or a value it does not name, and a field the page reads that no sample has, are kept
// in `faults` (a test ends with none). `hold()` makes the answers wait until a test lets them go, in the
// order it chooses. `errors` makes a route fail: by 'home', by a list's address, or by 'find' for every
// list. `fixed` answers a list's address with an answer as it stands (a sample of the contract), which is
// then held to the contract but not to the request's page size. `ledger` is the ledger, the records and
// the history the lists of stage P4 are made from (ledger-standin.mjs ledgerModel).
export function server({ home = HOME, reaches = reachModel() } = {}) {
  const srv = { home: structuredClone(home), reaches, ledger: ledgerModel(home), asked: [], faults: [], waiting: [], held: false, errors: new Map(), fixed: new Map(),
    items: { badRuns: 2, noTests: 3, noRun: 1, runsUnchecked: 0, noCode: 140, isolated: 4, quality: 3, findings: 5, withoutSchema: 2 },
    documents: new Map([['f_3b1c9d0e7a2f4c55', { path: 'docs/spec/orders.md', nodes: { L1: 2, L2: 3 } }]]),
    changes: new Map([['cs_20261110_cart', 3]]) };
  srv.hold = () => { srv.held = true; };
  srv.release = async (index = 0) => {
    const [found] = srv.waiting.splice(index, 1);
    found.go();
    await settled();
  };
  srv.free = async () => {
    srv.held = false;
    for (const found of srv.waiting.splice(0)) found.go();
    await settled();
  };
  srv.last = () => srv.asked[srv.asked.length - 1];
  srv.finds = () => srv.asked.filter((request) => request.path === '/api/find').map((request) => request.params);
  srv.homes = () => srv.asked.filter((request) => request.path === '/api/home').length;
  srv.request = async (path, { params } = {}) => {
    srv.asked.push(params ? { path, params } : { path });
    const reach = isReach(path, params);
    const ledger = isLedgerList(path, params);
    const wrong = reach ? lens.requestFaults(path, params) : ledger ? source.requestFaults(path, params) : requestFaults(path, params);
    if (wrong.length) {
      srv.faults.push(...wrong);
      throw apiError('INVALID_INPUT', wrong[0], 400);
    }
    if (srv.held) await new Promise((go) => { srv.waiting.push({ path, params, go }); });
    if (reach) {
      const { limit: size, ...asked } = params;
      const at = findAddress({ ...asked, offset: params.offset || 0 });
      const fail = srv.errors.get(at) || srv.errors.get('find');
      if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
      if (!srv.fixed.has(at)) return reachAnswer(srv.reaches, path, params, (sentence) => srv.faults.push(sentence));
      const answer = structuredClone(srv.fixed.get(at));
      srv.faults.push(...lens.answerFaults('reach', answer));
      return srv.raw ? answer : lens.strict('reach', answer, (sentence) => srv.faults.push(sentence));
    }
    if (ledger) {
      const { limit: size, ...asked } = params;
      const at = findAddress({ ...asked, offset: params.offset || 0 });
      const fail = srv.errors.get(at) || srv.errors.get('find');
      if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
      const fixed = srv.fixed.has(at);
      let answer;
      try {
        answer = fixed ? structuredClone(srv.fixed.get(at)) : ledgerAnswer(srv.ledger, srv.home.gui.snapshotHash, params);
      } catch (error) {
        throw apiError(error.code, error.message, error.status);
      }
      srv.faults.push(...source.answerFaults(params.kind, answer, fixed ? undefined : { path, params }));
      return srv.raw ? answer : source.strict(params.kind, answer, (sentence) => srv.faults.push(sentence));
    }
    const route = routeOf(path, params);
    const { kind, offset = 0, limit, ...given } = params || {};
    const address = route === 'home' ? 'home' : findAddress({ kind, ...given, offset });
    const fail = srv.errors.get(address) || (route === 'home' ? null : srv.errors.get('find'));
    if (fail) throw apiError(fail.code, fail.message || '', fail.status || 0);
    let answer;
    if (route === 'home') answer = structuredClone(srv.home);
    else if (srv.fixed.has(address)) answer = structuredClone(srv.fixed.get(address));
    else {
      const query = Object.fromEntries(KIND_ARGS[kind].map((name) => [name, given[name] === undefined ? null : given[name]]));
      const { head, rows } = listOf(srv, kind, query);
      answer = { result: { kind, query, total: rows.length, offset, limit, cut: null, head, rows: rows.slice(offset, offset + limit) }, gui: structuredClone(srv.home.gui) };
    }
    srv.faults.push(...answerFaults(route, answer, srv.fixed.has(address) ? undefined : { path, params }));
    if (route === 'workflows') { // what stage P3 made of the list: lens-contract.json's checks as well
      srv.faults.push(...lens.requestFaults(path, params), ...lens.answerFaults(route, answer, srv.fixed.has(address) ? undefined : { path, params }));
    }
    return srv.raw ? answer : strict(route, answer, (sentence) => srv.faults.push(sentence));
  };
  return srv;
}

// The Connections tab on the stand-in DOM: the screen of one Node with Home in its start, and the lists
// beside it, joined as app.mjs joins them. `calls` records what the screens ask of the page.
export function mount(t, { hash = '', home = HOME, recent = RECENT } = {}) {
  const dom = installDom();
  t.after(dom.remove);
  const focusRoot = dom.el('div');
  const findRoot = dom.el('div');
  findRoot.hidden = true;
  // The "model changed" button of the page's header and the monitor that lights it. The page stands on
  // the snapshot /api/project named when it was loaded (app.mjs loadProject): here the one the stand-in's
  // Home names first. The monitor is never started: no status is polled in these tests.
  const changed = dom.el('button');
  changed.setAttribute('id', 'model-changed');
  dom.document.body.append(changed, focusRoot, findRoot);
  const status = new StatusMonitor({});
  status.setLoaded(home.gui.snapshotHash);
  const p1 = focusServer(); // the Node routes of the first stage, for a Node a row opens, and the ladders of its reach
  const srv = server({ home, reaches: p1.ladders }); // the lists of the reach are made from the same reaches as the ladders
  // The lists of stage P4 name the Nodes of the model, and a Node's history has as many entries as its card says.
  srv.ledger = ledgerModel(srv.home, { targetOf: p1.source.targetOf,
    historyOf: (id) => (p1.source.histories.has(id) ? p1.source.histories.get(id) : p1.source.historyTotal) });
  p1.source.ledger = srv.ledger.state;
  for (const row of ruleRows(srv.home)) { // each rule of the lists: a Node, a rule by its ladders, and its scope
    const target = { id: row.id, key: row.key, title: row.title, layer: row.layer, type: row.type, lifecycle: row.lifecycle, standing: row.standing || (['approved', 'review'].includes(row.lifecycle) ? 'confirmed' : row.lifecycle) };
    p1.nodes.set(row.id, entryOf({ target }));
    for (const dir of ['down', 'up']) p1.ladders.set(target, dir, { ...USUAL[dir], rule: true });
    p1.lens.rule(ruleAnswer(row));
  }
  p1.lens.make = (id) => (/^a_file_\d{3}$|_(down|up)_/.test(id) ? fileAnswer(id) : null); // every file of the lists (of a rule, of a reach) has a screen
  const nav = fakeNav(hash);
  // `addressed`: the page read its first address (app.mjs sets it right before): Home asks for nothing sooner.
  const calls = { view: 'focus', center: 'focus', addressed: false, nodes: [], broken: [], review: [], reviewNames: [], failures: [], toasts: [], targets: [], details: [], later: [], search: 0,
    addresses: [], entries: [] };
  const page = { dom, focusRoot, findRoot, srv, p1, nav, calls, status, changed };
  // app.mjs showCenter: one of the two screens is on screen.
  page.show = (center) => {
    calls.center = center;
    focusRoot.hidden = center !== 'focus';
    findRoot.hidden = center !== 'find';
  };
  page.home = new HomeScreen({ request: srv.request, within: focusRoot, isOpen: () => calls.addressed && calls.view === 'focus' && calls.center === 'focus', layerNames: () => NAMES,
    openList: (query) => { page.show('find'); page.find.open(query); }, openReview: (address, names) => { calls.review.push(address); calls.reviewNames.push(names); },
    onFailure: (error) => calls.failures.push(`home ${error.code}`), onSnapshot: (hash) => status.saw(hash) });
  page.focus = new FocusScreen(focusRoot, { request: p1.request, nav, isOpen: () => calls.view === 'focus' && calls.center === 'focus', layerNames: () => NAMES, recent: () => recent,
    onTarget: (id, detail) => { calls.targets.push(id); if (detail) calls.details.push([id, detail]); }, openSearch: () => { calls.search += 1; }, home: () => page.home.element(), defaultLens,
    openList: (query) => { page.show('find'); page.find.open(query); }, openReview: (address, names) => { calls.review.push(address); calls.reviewNames.push(names); }, onSnapshot: (hash) => status.saw(hash),
    toast: (words) => calls.toasts.push(words) });
  page.find = new FindScreen(findRoot, { request: srv.request, nav, isOpen: () => calls.view === 'focus' && calls.center === 'find', layerNames: () => NAMES,
    openHome: () => { page.show('focus'); page.focus.home(); },
    openNode: (id, entry = 'link') => { // app.mjs openListNode
      calls.nodes.push(id);
      calls.entries.push(entry);
      page.show('focus');
      page.focus.start({ id }, { entry });
      keyboardToCenter(findRoot, focusRoot);
    },
    openAddress: (hash) => { // app.mjs openAddress: a new entry, then the page reads it
      calls.addresses.push(hash);
      if (nav.read() !== hash) nav.push(hash, null);
      return page.read();
    },
    openBroken: (path) => calls.broken.push(path), openReview: (address, names) => { calls.review.push(address); calls.reviewNames.push(names); },
    onFailure: (error) => calls.failures.push(`find ${error.code}`), onSnapshot: (hash) => status.saw(hash), toast: (words) => calls.toasts.push(words),
    later: (fn) => calls.later.push(fn) });
  // app.mjs showFocusRoute: the Connections screen at what the parts after #focus name.
  const showFocusRoute = (parts) => {
    page.focus.openRoute(parts);
    keyboardToCenter(findRoot, focusRoot);
  };
  // app.mjs readHash: what the page does with an address (typed, or after Back and Forward). An address of
  // the map that is gone is replaced by the address of what it named, in the entry there is.
  page.read = async () => {
    calls.addressed = true;
    const moved = addressOf(nav.read()).rewrite;
    if (moved) nav.replace(moved, null);
    const to = nav.read();
    if (isFindAddress(to)) {
      page.show('find');
      page.find.show();
      page.find.openRoute(to);
      keyboardToCenter(focusRoot, findRoot);
    } else {
      page.find.keep(); // setView: a list that is left keeps its scroll with its entry
      page.show('focus');
      page.focus.show();
      showFocusRoute(partsOf(to));
    }
    await settled();
  };
  page.open = async (to) => {
    if (to !== undefined && to !== nav.read()) nav.push(to, null);
    await page.read();
  };
  page.back = async (by = -1) => { // the browser's Back or Forward: the entry changes, then the page reads the address
    nav.go(by);
    await page.read();
  };
  // The scroll came to rest: what the lists wait for before they write it into the history entry.
  page.rest = () => { for (const fn of calls.later.splice(0)) fn(); };
  page.all = (selector, within = dom.document.body) => [...within.querySelectorAll(selector)];
  page.act = (act, within = dom.document.body) => [...within.querySelectorAll(`[data-act=${act}]`)];
  page.at = (act, at, within = dom.document.body) => page.act(act, within).find((el) => el.dataset.at === at);
  // A press: the keyboard is on the control, its listeners run, and what they started goes as far as it
  // can (an answer the server holds back is not waited for).
  page.press = async (el) => {
    assert.ok(el, 'the control to press is on the screen');
    el.focus();
    el.click().catch((error) => srv.faults.push(`a listener threw: ${error && error.stack ? error.stack : error}`));
    await settled();
  };
  page.title = () => findRoot.querySelector('[data-act=title]');
  page.rows = () => page.all('.fl-rows > li', findRoot);
  page.live = () => findRoot.querySelector('.fl-live').textContent;
  page.done = () => {
    assert.deepEqual(srv.faults, [], 'every request and every answer is one the contract allows, and the page read no field it does not have');
    assert.deepEqual(p1.faults, [], 'and so for the Node routes');
  };
  return page;
}
