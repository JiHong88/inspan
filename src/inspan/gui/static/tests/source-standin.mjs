// The stand-in of stage P4's routes for the Connections tab's tests (source-contract.json): the card's two
// lines and the Source lens of every Node of the model (GET /api/focus/node/{id}/source and its group
// route), document Focus, input batch Focus and ChangeSet Focus with their group routes, the way back from
// a file to its document (GET /api/focus/file/{id}/doc) and the number of a Node's history (GET /api/find
// kind=changes&node=<id>). Every answer starts as a copy of a sample of source-contract.json, the file the
// real routes are held to (tests/test_gui_source.py): every request and every answer goes through its
// checks, and the page gets each answer through `strict`, so a field it reads that no sample has is a fault.
//
// A page of the Source lens narrowed to one document has its real shape (`result.document` {id, path}, rows
// without `document`: a sample shows it). Two shapes no sample shows: a page of input batch Focus narrowed
// to one document (batchGroup with `document`, contract 4.4), and the way back from a file no document of
// the index has the path of (fileDoc with `document` null, contract 4.5). The first is checked as the page of
// the whole group it is a slice of (`document` null, each row with its document), the second as the sample
// with a document; the page reads neither field of the first, and reads the second as null.
import { CONTRACT, answerFaults, errorSample, idOf, requestFaults, routeOf, sample, strict } from './source-contract.mjs';

const { values } = CONTRACT;
const FOCUS = ['doc', 'batch', 'change'];
const NARROWED = ['sourceGroup', 'batchGroup'];
const SLICED = 'batchGroup'; // narrowed, with no sample of its own: checked as a slice of the whole group
const samples = (route) => Object.entries(CONTRACT.routes[route].samples);

// Whether a request is one of stage P4's routes (the search is not the screen's).
export const isSource = (path, params) => !['search', null].includes(routeOf(path, params || {}));

// The Node a request is about (the history's list names it by `node`), or the target of a Focus route.
export const sourceIdOf = (path, params) => (routeOf(path, params || {}) === 'changes' ? params.node : idOf(path));

// The card's lines and the Source lens of a Node as the sample `name` has them, for the Node `target` of the model.
export function sourceOf(target, name = 'a Node of two batches') {
  const answer = sample('source', name);
  const { id, key, title, layer, type, lifecycle } = target;
  const standing = target.standing || (['draft', 'deprecated'].includes(lifecycle) ? lifecycle : 'confirmed');
  answer.result.target = { id, key, title, layer, type, lifecycle, standing };
  return answer;
}

// What the stand-in knows: the answers tests set (by route and id), the rows of group routes they set, the
// totals of the history of Nodes, and whether the server reads a ledger: 'readable', 'none' (started
// without --ledger --index) or 'unreadable'. Everything else is the samples': a document, an input batch or
// a ChangeSet a sample names answers as that sample; a Node of the model has the card's lines and the lens of
// `sourceSample` (or of `sourceSamples.get(id)`), its history `historyTotal` entries. `snapshot`: the
// snapshot every answer says it was made from (the model's), or the samples' own when null.
export function sourceModel(targetOf, snapshot = null) {
  const model = { targetOf, ledger: 'readable', answers: new Map(), pages: new Map(), histories: new Map(), sourceSamples: new Map(),
    sourceSample: 'a Node of two batches', historyTotal: 3, snapshot };
  model.focus = (route, id) => {
    const set = model.answers.get(`${route}/${id}`);
    if (set) return structuredClone(set);
    if (route === 'source') {
      const target = targetOf(id);
      if (!target) return null;
      const name = model.ledger === 'none' ? 'without a ledger: a Node of two batches' : model.ledger === 'unreadable' ? 'a ledger that cannot be read'
        : model.sourceSamples.get(id) || model.sourceSample;
      return sourceOf(target, name);
    }
    if (route === 'fileDoc') {
      if (model.ledger !== 'readable') return unavailableOf('fileDoc', model.ledger);
      const found = samples('fileDoc').find(([, answer]) => answer.result && answer.result.id === id);
      return found ? structuredClone(found[1]) : { result: { id, document: null }, gui: structuredClone(samples('fileDoc')[0][1].gui) };
    }
    if (model.ledger !== 'readable' && route !== 'change') return unavailableOf(route, model.ledger);
    const named = samples(route).filter(([, answer]) => answer.result && answer.result.target.id === id);
    const pick = named.find(([name]) => name.startsWith('without a ledger') === (model.ledger === 'none')) || named.find(([name]) => !name.startsWith('without a ledger'));
    return pick ? structuredClone(pick[1]) : null;
  };
  return model;
}

// The answer of a screen of the ledger on a server without a readable ledger: result null, and why (a
// route with no sample of a ledger that cannot be read answers as one without a ledger).
function unavailableOf(route, ledger) {
  const name = samples(route).find(([, answer]) => answer.result === null && answer.gui.unavailable.state === (ledger === 'none' ? 'no_ledger' : 'ledger_unreadable'));
  return structuredClone((name || samples(route).find(([, answer]) => answer.result === null))[1]);
}

// Every row of one list of a Focus answer, as its group route gives them (the answer carries 6).
function rowsOf(route, answer, params) {
  const { result } = answer;
  if (route === 'sourceGroup') {
    const part = result.lens && result.lens[params.part];
    if (!part) return [];
    const groups = part.groups.filter((group) => params.document === undefined || group.document.id === params.document);
    return groups.flatMap((group) => group.rows.map((row) => (params.document === undefined ? { ...row, document: { id: group.document.id, path: group.document.path } } : row)));
  }
  if (route === 'docGroup') {
    const { group } = params;
    if (values.layers.includes(group)) return (result.nodes.layers.find((layer) => layer.layer === group) || { rows: [] }).rows;
    if (group === 'open') return result.open.rows;
    if (values.sectionStates.includes(group)) return result.open.rows.filter((row) => row.state === group);
    return result[group].rows;
  }
  if (route === 'batchGroup') {
    const { group } = params;
    if (group === 'sections') {
      return result.sections.groups.filter((found) => params.document === undefined || found.document.id === params.document)
        .flatMap((found) => found.rows.map((row) => (params.document === undefined ? { ...row, document: { id: found.document.id, path: found.document.path } } : row)));
    }
    if (group === 'assumptions') return result.assumptions.rows.map((text) => ({ text }));
    return result[group].rows;
  }
  const { group } = params;
  if (group === 'attempts') return result.attempts.rows;
  if (group === 'warnings') return result.warnings.rows.map((text) => ({ text }));
  const [entity, action] = group.split('.');
  return (result.operations.groups.find((found) => found.entity === entity && found.action === action) || { rows: [] }).rows;
}

// One page of a group route: the rows a test set for it (`model.pages`, keyed `<route>/<id>/<key>`, the key
// being the part or the group, then `/<document>` when it is narrowed), or the rows of its Focus answer.
function pageOf(model, route, id, params) {
  const focus = { sourceGroup: 'source', docGroup: 'doc', batchGroup: 'batch', changeGroup: 'change' }[route];
  const key = `${route}/${id}/${route === 'sourceGroup' ? params.part : params.group}${params.document === undefined ? '' : `/${params.document}`}`;
  const answer = model.focus(focus, id);
  if (!answer || answer.result === null) return null;
  const rows = model.pages.has(key) ? structuredClone(model.pages.get(key)) : rowsOf(route, answer, params);
  const offset = params.offset === undefined ? 0 : params.offset;
  const limit = params.limit === undefined ? values.page : params.limit;
  const page = sample(route, Object.keys(CONTRACT.routes[route].samples)[0]);
  const result = { id, ...(route === 'sourceGroup' ? { part: params.part } : { group: params.group }) };
  if (NARROWED.includes(route) && (route === 'sourceGroup' || params.group === 'sections')) result.document = null;
  if (route === 'sourceGroup' && params.document !== undefined) { // the document the page is narrowed to, as the lens names it
    const found = (answer.result.lens && answer.result.lens[params.part] ? answer.result.lens[params.part].groups : []).find((group) => group.document.id === params.document);
    result.document = { id: params.document, path: found ? found.document.path : `${params.document}.md` };
  }
  Object.assign(result, { total: rows.length, offset, limit, cut: null, rows: rows.slice(offset, offset + limit) });
  return { result, gui: page.gui };
}

// The history of a Node as the list of its entries answers it (its `total` is the number on the card).
function historyOf(model, params) {
  const answer = sample('changes', 'the entries of a Node of two batches');
  const target = model.targetOf(params.node);
  const total = model.histories.has(params.node) ? model.histories.get(params.node) : model.historyTotal;
  const offset = params.offset === undefined ? 0 : params.offset;
  const limit = params.limit === undefined ? values.page : params.limit;
  const { result } = answer;
  result.query.node = params.node;
  if (target) result.head.subject = { kind: 'node', id: target.id, key: target.key, title: target.title, layer: target.layer };
  result.head.cli = result.head.cli.replace(/n_[0-9a-f]+/, params.node);
  Object.assign(result, { total, offset, limit, rows: result.rows.slice(0, Math.max(0, Math.min(limit, total - offset))) });
  return answer;
}

// The answer of a request of stage P4, held to the contract: what is wrong with the request or the answer
// goes to `report`, and the page gets the answer through `strict`. An id the stand-in has no answer for is
// the contract's 404 of that kind.
export function sourceAnswer(model, path, params, report) {
  const given = params || {};
  const wrong = requestFaults(path, given);
  if (wrong.length) {
    report(...wrong);
    throw Object.assign(new Error(wrong[0]), { code: 'INVALID_INPUT', status: 400 });
  }
  const route = routeOf(path, given);
  const id = idOf(path);
  let answer;
  if (route === 'changes') answer = historyOf(model, given);
  else if (FOCUS.includes(route) || route === 'source' || route === 'fileDoc') answer = model.focus(route, id);
  else {
    if (model.ledger !== 'readable' && route !== 'changeGroup') {
      throw Object.assign(new Error('the Source lens needs a server started with --ledger and --index'), { code: 'INVALID_INPUT', status: 400 }); // contract 3.6, 4.2
    }
    answer = pageOf(model, route, id, given);
  }
  if (!answer) {
    const name = { source: 'a Node the model does not have', sourceGroup: 'a Node the model does not have', doc: 'a document the ledger does not have',
      docGroup: 'a document the ledger does not have', batch: 'a batch the ledger does not have', batchGroup: 'a batch the ledger does not have',
      change: 'a ChangeSet the history does not have', changeGroup: 'a ChangeSet the history does not have', fileDoc: 'a file the model does not have' }[route];
    const { status, body } = errorSample(name);
    throw Object.assign(new Error(body.error.message), { code: body.error.code, status });
  }
  if (model.snapshot && !model.answers.has(`${route}/${id}`)) answer.gui.snapshotHash = model.snapshot;
  // A page of input batch Focus narrowed to one document is checked as the slice of the group's page it is,
  // and a file with no document at its path as the sample with one (see the head of this file).
  const narrowed = route === SLICED && given.document !== undefined && answer.result.document === null;
  if (route === 'fileDoc' && answer.result && answer.result.document === null) {
    const whole = structuredClone(answer);
    whole.result.document = sample('fileDoc', 'a registered file at a document path').result.document;
    report(...answerFaults(route, whole, { path, params: given }));
  } else if (narrowed) {
    const whole = structuredClone(answer);
    for (const row of whole.result.rows) row.document = { id: given.document, path: 'a narrowed page' };
    const { document, ...asked } = given;
    report(...answerFaults(route, whole, { path, params: asked }));
    answer.result.document = { id: given.document, path: 'a narrowed page' };
  } else report(...answerFaults(route, answer, { path, params: given }));
  return strict(route, answer, report);
}
