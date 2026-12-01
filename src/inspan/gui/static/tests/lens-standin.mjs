// The stand-in of the reach (lens-contract.json) the page's tests share: the reach of a Node in one
// direction, made as the contract says, from which its ladder and every list of it are built. So each
// number of a ladder is the `total` of the list it opens here, as it is on the real server (one function
// gives both there). Every answer goes through the contract's checks (lens-contract.mjs): a request, an
// argument or a field it does not name is a fault, and so is a value it does not allow.
import { CONTRACT, answerFaults, byCodePoint, errorSample, idOf, requestFaults, routeOf, sample, strict } from './lens-contract.mjs';

const { values } = CONTRACT;
const LADDER = sample('ladder', 'a workflow whose reach breaks');
const WHOLE = sample('reach', 'everything a workflow reaches');
const CONFIRMED = sample('reach', 'the confirmed part, where Core reports unreadable records around it');
const pad = (n) => String(n).padStart(3, '0');
const rank = (row) => [row.why ? row.why.depth : 0, row.key, row.id];
const before = (a, b) => (a.map((part, i) => (typeof part === 'number' ? part - b[i] : byCodePoint(part, b[i]))).find((difference) => difference) || 0);
const fault = (code, message, status) => Object.assign(new Error(message), { code, status });

// What a Node of the model reaches when a test says nothing of it: something down, something up.
export const USUAL = { down: { steps: { L4: [2, 1, 3], L6: [1, 0, 1] }, breaks: 2 }, up: { steps: { L0: [1, 0, 0], L1: [1, 1, 0] } } };

// A reach: the target (the six fields of a Node row), the direction, whether the target declares a rule's
// scope, the Nodes reached and the files bound to them. `steps` is {layer: [confirmed, suggested, files]}:
// the Nodes of that layer reached through confirmed Edges, the ones only suggested Edges add, and the
// files bound to them, of which `shared` are bound to the first Nodes of the first two layers that have
// files (each in both steps, once in the total). The first `breaks` Nodes in the contract's order (L0 is
// never a break upward) lack a confirmed implements binding; one reached through a suggested Edge has the
// review entry of its path, one reached through confirmed Edges only may have suggested bindings.
// `titles`: a function that gives the title of the `at`th Node of a layer.
export function reachOf(target, dir, { steps = {}, shared = 0, breaks = 0, rule = false, titles = (layer, at) => `Node ${at} of ${layer} reached ${dir}` } = {}) {
  const from = values.layers.indexOf(target.layer);
  const nodes = [];
  for (const layer of values.layers) {
    const [confirmed = 0, suggested = 0] = steps[layer] || [];
    for (let at = 0; at < confirmed + suggested; at += 1) {
      const basis = at < confirmed ? 'confirmed' : 'suggested';
      const id = `${target.id}_${dir}_${layer}_${pad(at)}`.slice(-80);
      nodes.push({ id, key: `${dir === 'down' ? 'D' : 'U'}${layer[1]}-${pad(at)}`, title: titles(layer, at), layer, type: 'screen', lifecycle: 'draft',
        depth: Math.max(1, Math.abs(values.layers.indexOf(layer) - from)), basis, missing: [], suggestedBindings: 0, review: null });
    }
  }
  nodes.sort((a, b) => before([a.depth, a.key, a.id], [b.depth, b.key, b.id]));
  let marked = 0;
  for (const node of nodes) {
    if (marked >= breaks || (dir === 'up' && node.layer === 'L0')) continue;
    node.missing = ['implements'];
    if (node.basis === 'suggested') node.review = { address: values.addresses.review.replace('{dir}', dir).replace('{target}', target.id).replace('{id}', node.id), suggested: 1 + (marked % 3) };
    else node.suggestedBindings = marked % 2;
    marked += 1;
  }
  if (marked < breaks) throw new Error(`the reach has room for ${marked} breaks, not ${breaks}`);
  const first = (layer) => nodes.find((node) => node.layer === layer);
  const withFiles = values.layers.filter((layer) => (steps[layer] || [])[2] > 0);
  const sharing = shared ? withFiles.slice(0, 2) : [];
  if (shared && sharing.length < 2) throw new Error('shared files need two layers with files');
  const files = [];
  const binding = (node, at) => ({ relation: 'implements', status: at % 4 === 3 ? 'suggested' : 'confirmed', unit: at % 2 ? null : `unit_${at}`, node });
  for (const layer of withFiles) {
    const own = steps[layer][2] - (sharing.includes(layer) ? shared : 0);
    if (!first(layer) || own < 0) throw new Error(`the files of ${layer} need a Node of ${layer}`);
    for (let at = 0; at < own; at += 1) {
      files.push({ id: `a_${target.id}_${dir}_${layer}_${pad(at)}`.slice(0, 80), path: `src/${layer.toLowerCase()}/${dir}/file${pad(at)}.py`, condition: at === 1 ? 'stale' : null,
        bound: [binding(first(layer), at)] });
    }
  }
  for (let at = 0; at < shared; at += 1) {
    files.push({ id: `a_${target.id}_${dir}_shared_${pad(at)}`.slice(0, 80), path: `src/shared/${dir}/file${pad(at)}.py`, condition: null,
      bound: sharing.map((layer, i) => binding(first(layer), at + i)) });
  }
  return { target: { ...target }, dir, rule, nodes, files };
}

// The steps of a workflow's downward reach from the four numbers of its row (`reach` of kind=workflows):
// one step, L3, so that each of the four is the total of the list it opens.
export const totalsSpec = ({ confirmed, suggested, files, breaks }) => ({ steps: { L3: [confirmed, suggested, files] }, breaks });

const nodeRef = (node) => ({ id: node.id, key: node.key, layer: node.layer });

// A Node of the reach as a row of the lists and of the ladder's breaks.
function nodeRow(reach, node, mark) {
  const { target } = reach;
  const why = mark === 'breaks' ? { kind: 'break', depth: node.depth, basis: node.basis, missing: [...node.missing], suggestedBindings: node.suggestedBindings, review: node.review ? { ...node.review } : null }
    : { kind: 'reach', depth: node.depth, basis: node.basis, via: { edgeId: `e_${node.id}`.slice(0, 80), type: 'depends_on', status: node.basis, node: nodeRef(target) } };
  return { id: node.id, key: node.key, title: node.title, layer: node.layer, type: node.type, lifecycle: node.lifecycle, standing: ['approved', 'review'].includes(node.lifecycle) ? 'confirmed' : node.lifecycle,
    marks: { isolated: false, suggestedOnly: false, missing: [...node.missing] }, why };
}

// The files bound to the Nodes of `nodes`, each with its bindings to them.
function filesOf(reach, nodes) {
  const ids = new Set(nodes.map((node) => node.id));
  return reach.files.map((file) => ({ ...file, bound: file.bound.filter((binding) => ids.has(binding.node.id)) })).filter((file) => file.bound.length)
    .sort((a, b) => before([a.path, a.id], [b.path, b.id]));
}

const breaksOf = (reach) => reach.nodes.filter((node) => node.missing.length);

// The ladder of a reach (GET /api/focus/node/{id}/reach?dir=), as the contract makes it.
export function ladderAnswer(reach) {
  const of = (layer) => reach.nodes.filter((node) => node.layer === layer);
  const steps = values.layers.map((layer) => ({ layer, confirmed: of(layer).filter((node) => node.basis === 'confirmed').length,
    suggested: of(layer).filter((node) => node.basis === 'suggested').length, files: filesOf(reach, of(layer)).length }));
  const sum = (name) => steps.reduce((total, step) => total + step[name], 0);
  const breaks = breaksOf(reach);
  const target = { ...LADDER.result.target, ...reach.target };
  return { result: { target, rule: reach.rule, dir: reach.dir, steps, total: { confirmed: sum('confirmed'), suggested: sum('suggested'), files: filesOf(reach, reach.nodes).length, nodes: reach.nodes.length },
    breaks: { total: breaks.length, rows: breaks.slice(0, values.breaksMax).map((node) => nodeRow(reach, node, 'breaks')) }, cut: null }, gui: structuredClone(LADDER.gui) };
}

// A list of a reach (GET /api/find?kind=reach): the Nodes (all, a part, the breaks) or the files, of
// one layer or of all, one page. Only the whole downward reach and its confirmed part have a command,
// written as the samples write it.
export function listAnswer(reach, { node, dir, layer = null, mark = null, offset = 0, limit = values.page }) {
  const { target } = reach;
  const nodes = reach.nodes.filter((found) => (layer === null || found.layer === layer) && (mark === null || mark === 'files' || (mark === 'breaks' ? found.missing.length : found.basis === mark)));
  const rows = mark === 'files' ? filesOf(reach, nodes).map((file) => ({ id: file.id, path: file.path, condition: file.condition,
    bindings: file.bound.slice(0, values.bindingsMax).map((binding) => ({ relation: binding.relation, status: binding.status, unit: binding.unit, node: nodeRef(binding.node) })),
    bindingTotal: file.bound.length, why: { kind: 'bound', nodes: new Set(file.bound.map((binding) => binding.node.id)).size } }))
    : nodes.map((found) => nodeRow(reach, found, mark)).sort((a, b) => before(rank(a), rank(b)));
  const command = dir === 'down' && layer === null && (mark === null || mark === 'confirmed') ? (mark ? CONFIRMED : WHOLE).result.head : null;
  const head = { title: `reach.${dir}.${mark || 'all'}`, cli: command ? command.cli.replace(command.subject.id, node) : null, field: command ? '' : null,
    subject: { kind: 'node', id: target.id, key: target.key, title: target.title, layer: target.layer } };
  return { result: { kind: 'reach', query: { node, dir, layer, mark }, total: rows.length, offset, limit, cut: null, head, rows: rows.slice(offset, offset + limit) },
    gui: structuredClone(WHOLE.gui) };
}

// The reaches of a model: made on first ask from the target `targetOf(id)` gives (or one a test put) and
// the steps a test set for it, else USUAL. `fix(answer)` answers the ladder of its target and direction
// with that answer as it stands (a sample of the contract).
export function reachModel(targetOf = () => null) {
  const made = new Map();
  const specs = new Map();
  const targets = new Map();
  const fixed = new Map();
  return {
    set(target, dir, spec) {
      targets.set(target.id, target);
      specs.set(`${target.id}/${dir}`, spec);
      made.delete(`${target.id}/${dir}`);
    },
    fix(answer) {
      fixed.set(`${answer.result.target.id}/${answer.result.dir}`, structuredClone(answer));
    },
    fixedOf(id, dir) {
      const found = fixed.get(`${id}/${dir}`);
      return found ? structuredClone(found) : null;
    },
    get(id, dir) {
      const key = `${id}/${dir}`;
      if (made.has(key)) return made.get(key);
      const target = targets.get(id) || targetOf(id);
      if (!target) return null;
      const reach = reachOf(target, dir, specs.get(key) || USUAL[dir]);
      made.set(key, reach);
      return reach;
    },
  };
}

// Whether a request is one of the reach (a ladder or a list of it).
export const isReach = (path, params) => ['ladder', 'reach'].includes(routeOf(path, params || {}));

// The answer of a request of the reach, held to the contract: what is wrong with the request or the
// answer goes to `report`, and the page gets the answer through `strict` (a field it reads that no sample
// has is reported too). A Node the model does not have is the contract's 404.
export function reachAnswer(model, path, params, report) {
  const wrong = requestFaults(path, params);
  if (wrong.length) {
    wrong.forEach((sentence) => report(sentence));
    throw fault('INVALID_INPUT', wrong[0], 400);
  }
  const route = routeOf(path, params);
  const id = route === 'ladder' ? idOf(path) : params.node;
  const kept = route === 'ladder' ? model.fixedOf(id, params.dir) : null;
  const reach = kept ? null : model.get(id, params.dir);
  if (!kept && !reach) {
    const { status, body } = errorSample('a Node the model does not have');
    throw fault(body.error.code, body.error.message, status);
  }
  const answer = kept || (route === 'ladder' ? ladderAnswer(reach) : listAnswer(reach, params));
  answerFaults(route, answer, { path, params }).forEach((sentence) => report(sentence));
  return strict(route, answer, report);
}

// --- rule Focus and file Focus ------------------------------------------------------------------------
// The answers of GET /api/focus/rule/{id} and GET /api/focus/file/{id} by id: a sample of the contract as
// it stands, or one a test made from it (`rule(answer)`, `file(answer, pages)`). The group route of a file
// answers one page of the whole rows of a group (`pages`: {L4: rows, units: [{name}], rules: rows}), else
// of the rows its answer carries; `page(answer)` answers one page with an answer as it stands (a sample).
// `make(id)`, when a test sets it, makes the answer of a file the model has no other answer for.
export function focusLensModel() {
  const rules = new Map();
  const files = new Map();
  const pages = new Map();
  const lens = {
    make: null, // (id) => the answer (or {answer, pages}) of a file the model has no other answer for
    makeRule: null, // (id) => the answer of a Node of the model that no test gave a scope (the real server answers `unscoped`)
    rule(answer) {
      rules.set(answer.result.target.id, structuredClone(answer));
      return answer.result.target.id;
    },
    file(answer, whole = {}) {
      files.set(answer.result.target.id, { answer: structuredClone(answer), pages: structuredClone(whole) });
      return answer.result.target.id;
    },
    page(answer) {
      const { id, group, offset } = answer.result;
      pages.set(`${id}/${group}/${offset}`, structuredClone(answer));
    },
    ruleOf(id) {
      if (!rules.has(id) && lens.makeRule) {
        const made = lens.makeRule(id);
        if (made) lens.rule(made);
      }
      return rules.has(id) ? structuredClone(rules.get(id)) : null;
    },
    fileOf(id) {
      if (!files.has(id) && lens.make) {
        const made = lens.make(id);
        if (made) lens.file(made.answer || made, made.pages || {});
      }
      return files.has(id) ? structuredClone(files.get(id)) : null;
    },
    pageOf: (id, group, offset) => (pages.has(`${id}/${group}/${offset}`) ? structuredClone(pages.get(`${id}/${group}/${offset}`)) : null),
  };
  return lens;
}

// The rules and files of the samples of the contract (the cut ones aside: a test puts those itself).
export function sampleLens() {
  const lens = focusLensModel();
  for (const name of ['a rule with a file that deviates', 'a Node that is not a rule', 'a rule without a usable glob, in a model Core refuses']) lens.rule(sample('rule', name));
  const group = (name) => sample('fileGroup', name).result.rows;
  lens.file(sample('file', 'a file with units, Nodes of two layers and two rules'), { L4: group('the bindings of one layer'), units: group('the unit names'), rules: group('the rules of the path') });
  lens.file(sample('file', 'a file with no binding, in the scope of a rule'));
  lens.file(sample('file', 'a file that follows a Node the model cannot read, so Core cannot judge its rules'));
  return lens;
}

// What rule Focus answers for a Node that declares no appliesTo: `unscoped`, no glob, no file in scope,
// and the files bound to it (`bound`) outside the scope.
export function unscopedOf(target, bound = 0) {
  const answer = sample('rule', 'a Node that is not a rule');
  const { id, key, title, layer, type, lifecycle } = target;
  Object.assign(answer.result, { target: { id, key, title, layer, type, lifecycle, standing: target.standing || (['approved', 'review'].includes(lifecycle) ? 'confirmed' : lifecycle) }, coverage: { ...answer.result.coverage, boundOutsideScope: bound } });
  answer.result.cli = answer.result.cli.replace(sample('rule', 'a Node that is not a rule').result.target.id, id);
  return answer;
}

// Whether a request is one of rule Focus or file Focus.
export const isFocusLens = (path, params) => ['rule', 'file', 'fileGroup'].includes(routeOf(path, params || {}));

// The answer of a request of rule Focus or file Focus, held to the contract as reachAnswer holds its own.
// An id the model has no answer for is the contract's 404 (a Node's for a rule, a file's for a file).
export function focusLensAnswer(model, path, params, report) {
  const wrong = requestFaults(path, params);
  if (wrong.length) {
    wrong.forEach((sentence) => report(sentence));
    throw fault('INVALID_INPUT', wrong[0], 400);
  }
  const route = routeOf(path, params);
  const id = idOf(path);
  const missing = (name) => {
    const { status, body } = errorSample(name);
    return fault(body.error.code, body.error.message.replace(/\S+$/, id), status);
  };
  let answer;
  if (route === 'rule') {
    answer = model.ruleOf(id);
    if (!answer) throw missing('a Node the model does not have');
  } else {
    const found = model.fileOf(id);
    if (!found) throw missing('a file the model does not have');
    if (route === 'file') answer = found.answer;
    else {
      const { group } = params;
      const offset = params.offset === undefined ? 0 : params.offset;
      const limit = params.limit === undefined ? values.page : params.limit;
      const { result } = found.answer;
      if (group === 'rules' && result.rules === null) throw fault('INVALID_INPUT', `the rules of ${result.target.path} cannot be judged`, 400);
      const carried = group === 'units' ? result.units.rows.map((name) => ({ name })) : group === 'rules' ? result.rules.rows
        : (result.groups.find((entry) => entry.key === group) || { rows: [] }).rows;
      const rows = found.pages[group] || carried;
      answer = model.pageOf(id, group, offset)
        || { result: { id, group, total: rows.length, offset, limit, cut: null, rows: rows.slice(offset, offset + limit) }, gui: structuredClone(LADDER.gui) };
    }
  }
  answerFaults(route, answer, { path, params }).forEach((sentence) => report(sentence));
  return strict(route, answer, report);
}
