// The four lists of stage P4 for the stand-in server of Home and the lists (home-standin.mjs): GET /api/find
// kind=documents, batches, questions and changes, as source-contract.json says (the file the real routes
// are held to, tests/test_gui_source.py). Every row starts as a copy of a row of one of its samples, and
// every command line and every head is a sample's: the stand-in writes no command of its own.
//
// The lists are made from the Home answer, as the server makes Home's launchers from them: the documents
// with an open section are as many as the launcher `documents` counts, every document as many as its
// whole, the ChangeSet records as many as the launcher `changes` counts. Without a readable ledger (the
// launcher `documents` says why it has no number) the three lists of the ledger have no rows and their
// head says why, in the server's words; the ChangeSets need no ledger. The first rows are the samples'
// own, so a row a test opens has its screen in source-standin.mjs (document, batch and ChangeSet Focus).
import { CONTRACT, errorSample, sample } from './source-contract.mjs';

const { values } = CONTRACT;
const pad = (n) => String(n).padStart(3, '0');
const rowsOf = (route, name) => sample(route, name).result.rows;
const headOf = (route, name) => sample(route, name).result.head;
const OPEN_DOCUMENTS = rowsOf('documents', 'the open documents');
const BATCHES = rowsOf('batches', 'every batch');
const QUESTIONS = rowsOf('questions', 'every question');
const RECORDS = rowsOf('changes', 'the records');
const NOT_RECORDS = rowsOf('changes', 'every entry').filter((row) => row.source !== 'changeset');
const OF_NODE = sample('changes', 'the entries of a Node of two batches').result;
const GUI = sample('documents', 'every document').gui;
const UNAVAILABLE = {
  none: headOf('documents', 'without a ledger: every document').unavailable,
  unreadable: headOf('documents', 'a ledger that cannot be read').unavailable,
};

export const isLedgerList = (path, params) => path === '/api/find' && Boolean(params) && values.kinds.includes(params.kind);

// One document of the index: the `at`th, with an open section or none. The first ones are the samples'.
function documentRow(at, open) {
  const row = structuredClone(OPEN_DOCUMENTS[at % OPEN_DOCUMENTS.length]);
  if (!open || at >= OPEN_DOCUMENTS.length) Object.assign(row, { id: `f_doc_${pad(at)}`, path: `docs/part-${pad(at)}.md`, file: null });
  if (!open) Object.assign(row, { states: { pending: 0, batched: 0, reflected: row.sections, reference: 0, excluded: 0, deferred: 0 }, open: 0 });
  delete row.why;
  return row;
}

// The ledger, the records and the history of the stand-in, from a Home answer. `targetOf(id)` names a Node
// of the model ({id, key, title, layer, ...}) or null; `historyOf(id)` gives the number of entries of a Node
// (the number of its card's history line: mount() passes source-standin.mjs's).
export function ledgerModel(home, { targetOf = () => null, historyOf = () => 3 } = {}) {
  const launcher = (key) => home.result.launchers.find((entry) => entry.key === key) || { number: 0, of: 0, unknown: null };
  const docs = launcher('documents');
  const state = docs.unknown === 'no_ledger' ? 'none' : docs.unknown === 'ledger_unreadable' ? 'unreadable' : 'readable';
  const documents = Array.from({ length: docs.of || 0 }, (_, at) => documentRow(at, at < (docs.number || 0)));
  const firsts = documents.length ? documents : [documentRow(0, true)];
  // The samples' batches, then reflected ones, each with one document of the index.
  const batches = [...structuredClone(BATCHES), ...Array.from({ length: 46 }, (_, at) => {
    const first = firsts[at % firsts.length];
    return { ...structuredClone(BATCHES[BATCHES.length - 1]), id: `b_gen_${pad(at)}`, state: 'reflected', proposalId: `prop_gen_${pad(at)}`, changeSetId: `chg_gen_${pad(at)}`,
      revision: 10 + at, first: { id: first.id, path: first.path }, why: null };
  })];
  const questions = [...structuredClone(QUESTIONS), ...Array.from({ length: 4 }, (_, at) => ({ ...structuredClone(QUESTIONS[0]), id: `q_gen_${pad(at)}`,
    batchId: batches[BATCHES.length + at].id, proposalId: batches[BATCHES.length + at].proposalId, blocking: at === 0, text: `Generated question ${at}?`,
    first: batches[BATCHES.length + at].first }))];
  const records = Array.from({ length: launcher('changes').number || 0 }, (_, at) => (at < RECORDS.length ? structuredClone(RECORDS[at])
    : { ...structuredClone(RECORDS[at % RECORDS.length]), id: `chg_gen_${pad(at)}` }));
  return { state, documents, batches, questions, records, entries: [...records, ...structuredClone(NOT_RECORDS)], targetOf, historyOf };
}

const fail = (name) => {
  const { status, body } = errorSample(name);
  throw Object.assign(new Error(body.error.message), { code: body.error.code, status });
};

// The head of a list of the ledger: its title, the command whose field gives its total (a sample's), its subject.
function head(title, { from = null, subject = null } = {}) {
  const made = from ? structuredClone(from) : { title, cli: null, field: null, subject: null, unavailable: null };
  return { ...made, title, subject, unavailable: null };
}

// {head, rows} of one list (rows whole, with their why), or an error of the contract thrown.
function listOf(model, kind, query) {
  if (kind === 'changes') {
    if (query.node) {
      const target = model.targetOf(query.node);
      const total = model.historyOf(query.node);
      const made = head('changes.node', { from: OF_NODE.head, subject: target ? { kind: 'node', id: target.id, key: target.key, title: target.title, layer: target.layer } : null });
      made.cli = made.cli.replace(OF_NODE.query.node, query.node);
      return { head: made, rows: Array.from({ length: total }, (_, at) => ({ ...structuredClone(OF_NODE.rows[at % OF_NODE.rows.length]), ...(at < OF_NODE.rows.length ? {} : { id: `chg_node_${pad(at)}` }) })) };
    }
    if (query.every) return { head: head('changes.every', { from: headOf('changes', 'every entry') }), rows: model.entries.map((row) => ({ ...row, why: { kind: 'entry', source: row.source } })) };
    // `inspan log` counts every entry: its total is the list's only while every entry has a record file.
    return { head: head('changes.records'), rows: model.records.map((row) => ({ ...row, why: { kind: 'record' } })) };
  }
  const title = kind === 'documents' ? `documents.${query.every ? 'every' : 'open'}`
    : kind === 'batches' ? `batches.${['state', 'document'].filter((name) => query[name]).join('.') || 'all'}`
      : `questions.${[...(query.blocking ? [query.blocking === 'true' ? 'blocking' : 'nonblocking'] : []), ...['batch', 'document'].filter((name) => query[name])].join('.') || 'all'}`;
  if (model.state !== 'readable') return { head: { title, cli: null, field: null, subject: null, unavailable: structuredClone(UNAVAILABLE[model.state]) }, rows: null };
  if (kind === 'documents') {
    if (query.every) return { head: head(title, { from: headOf('documents', 'every document') }), rows: model.documents.map((row) => ({ ...row, why: { kind: 'indexed', open: row.open } })) };
    return { head: head(title), rows: model.documents.filter((row) => row.open > 0).map((row) => ({ ...row, why: { kind: 'open', sections: row.open } })) };
  }
  let subject = null;
  if (query.document) {
    const found = model.documents.find((row) => row.id === query.document);
    if (!found) fail('a document the ledger does not have');
    subject = { kind: 'document', id: found.id, path: found.path };
  }
  const inDocument = (row) => !query.document || (row.first && row.first.id === query.document);
  if (kind === 'batches') {
    const rows = model.batches.filter((row) => (!query.state || row.state === query.state) && inDocument(row))
      .map((row) => ({ ...row, why: query.document ? { kind: 'document', sections: row.sections } : query.state ? { kind: 'state' } : { kind: 'ledger' } }));
    return { head: head(title, { from: query.state || query.document ? null : headOf('batches', 'every batch'), subject }), rows };
  }
  if (query.batch) {
    const batch = model.batches.find((row) => row.id === query.batch);
    if (!batch) fail('a batch the questions are narrowed to that the ledger does not have');
    subject = { kind: 'batch', id: batch.id, state: batch.state };
  }
  const rows = model.questions.filter((row) => (!query.blocking || String(row.blocking) === query.blocking) && (!query.batch || row.batchId === query.batch) && inDocument(row))
    .map((row) => ({ ...row, why: { kind: 'recorded', batchState: row.batchState } }));
  // The command of the counts (gui_source.list_entries): `bulk map` without a batch, `bulk status` for one batch alone.
  let from = null;
  if (!query.batch && query.blocking !== 'false') {
    from = structuredClone(headOf('questions', query.document ? 'the questions of a document in every state' : 'every question'));
    if (query.document) from.cli = from.cli.replace(sample('questions', 'the questions of a document in every state').result.query.document, query.document);
    from.field = query.blocking ? 'counts.questions.blocking' : 'counts.questions.total';
  } else if (!query.document && query.blocking !== 'false') {
    from = structuredClone(headOf('questions', 'the questions of a batch reflected'));
    from.field = `batches[batchId=${query.batch}].${query.blocking ? 'blockingQuestions' : 'questions'}`;
  }
  return { head: head(title, { from, subject }), rows };
}

// The answer of one request of a list of stage P4 (`params` as the page's api module gets them).
export function ledgerAnswer(model, snapshot, params) {
  const { kind, offset = 0, limit = values.page } = params;
  const names = CONTRACT.routes[kind].arguments.accepted.filter((name) => !['kind', 'offset', 'limit'].includes(name));
  const query = Object.fromEntries(names.map((name) => [name, params[name] === undefined ? null : params[name]]));
  const { head: made, rows } = listOf(model, kind, query);
  const gui = { ...structuredClone(GUI), snapshotHash: snapshot };
  return { result: { kind, query, total: rows ? rows.length : null, offset, limit, cut: null, head: made, rows: rows ? rows.slice(offset, offset + limit) : [] }, gui };
}
