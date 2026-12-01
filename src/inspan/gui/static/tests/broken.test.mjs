import assert from 'node:assert/strict';
import test from 'node:test';

import { brokenName, brokenTitle, firstError, othersToRepair, repairCommands, repairFor, unavailable } from '../broken.mjs';
import { previewError } from '../docs.mjs';
import { harnessStages } from '../harness.mjs';

// Entries as /api/project and /api/overview list them.
const schemaNode = { entity: 'node', id: 'n_a', idSource: 'document', path: 'model/nodes/n_a.json', cause: 'schema',
  errors: [{ pointer: '/title', message: "'title' is a required property" }], hint: { key: 'DOM-009', layer: 'L1' } };
const jsonNode = { entity: 'node', id: 'n_b', idSource: 'filename', path: 'model/nodes/n_b.json', cause: 'invalid_json',
  errors: [], hint: {} };
const edge = { entity: 'edge', id: 'e_x', idSource: 'document', path: 'model/edges/e_x.json', cause: 'schema',
  errors: [{ pointer: '/status', message: 'bad' }], hint: { from: 'n_1', to: 'n_a' } };

test('a broken record is named by its readable key and shows its first error', () => {
  assert.equal(brokenName(schemaNode), 'DOM-009');
  assert.equal(brokenName(jsonNode), 'n_b', 'the file stem stands in');
  assert.equal(firstError(schemaNode), "/title: 'title' is a required property");
  assert.equal(firstError(jsonNode), 'invalid_json');
});

test('a broken record without a title is named by what it is: an Edge by its ends, an Artifact by its file', () => {
  assert.equal(brokenTitle({ ...schemaNode, hint: { key: 'DOM-009', title: '운송장 상태' } }), '운송장 상태');
  assert.equal(brokenTitle(schemaNode), null, 'a Node whose title cannot be read has none');
  const neighbors = { n_1: { key: 'ARC-005', title: '웨이브' }, n_a: { key: 'DOM-026', title: '상태 전이' } };
  assert.equal(brokenTitle(edge, neighbors), 'ARC-005 → DOM-026');
  assert.equal(brokenTitle(edge, { n_1: neighbors.n_1 }), 'ARC-005 → n_a', 'an end without a label keeps its id');
  assert.equal(brokenTitle(edge), 'n_1 → n_a');
  assert.equal(brokenTitle({ ...edge, hint: { from: 'n_1' } }, neighbors), 'ARC-005 → ?', 'an end the file does not say');
  assert.equal(brokenTitle({ ...edge, hint: {} }), null);
  assert.equal(brokenTitle({ entity: 'artifact', id: 'a_1', hint: { path: 'app/src/wave.py' } }), 'app/src/wave.py');
  assert.equal(brokenTitle({ entity: 'artifact', id: 'a_1', hint: {} }), null);
  assert.equal(brokenTitle({ entity: 'view', id: 'v_1' }), null, 'no hint at all');
});

test('the model stage turns err and carries the count when the overview lists broken records', () => {
  const overview = {
    project: { approvalMode: 'strict' }, counts: { nodes: 8, edges: 13 }, validation: { status: 'failed' },
    implementation: { artifacts: { files: 0, units: 0 }, drift: { status: 'clean' },
      coverage: { withImplements: 0, implementationNodes: 5, specsWithPassingRun: 0, specNodes: 2 } },
    broken: { count: 2, byKind: { node: 2 }, items: [schemaNode, jsonNode], detached: [] },
  };
  const model = (o) => harnessStages({ overview: o, status: null, history: null, bulk: null }).find((s) => s.id === 'model');
  assert.deepEqual([model(overview).broken, model(overview).tone], [2, 'err']);
  const healthy = { ...overview, validation: { status: 'passed' } };
  delete healthy.broken;
  assert.deepEqual([model(healthy).broken, model(healthy).tone], [0, '']);
});

test('a failed preview yields its error envelope, a document yields none', async () => {
  const response = (status, body) => ({ ok: status < 400, status, json: async () => (typeof body === 'string' ? JSON.parse(body) : body) });
  assert.equal(await previewError(response(200, '<html>')), null);
  assert.deepEqual(await previewError(response(404, { error: { code: 'NOT_FOUND', message: 'no view' } })),
    { code: 'NOT_FOUND', message: 'no view' });
  assert.deepEqual(await previewError(response(500, 'not json')), { code: 'INTERNAL_ERROR', message: 'HTTP 500' });
});

test('a read that needs a valid model says why it is empty instead of failing on null', () => {
  const refused = { code: 'INVALID_MODEL', message: 'model/nodes/n_a.json: /title …; run inspan validate' };
  // /api/nodes/<id>/code-targets while any record is broken: 200, null results, gui.unavailable.
  assert.equal(unavailable({ result: { codeTargets: null, testRuns: null }, gui: { unavailable: refused } }, 'codeTargets'), refused);
  assert.equal(unavailable({ result: { codeTargets: null }, gui: {} }, 'codeTargets').code, 'INVALID_MODEL', 'null without a reason');
  assert.equal(unavailable({ result: { codeTargets: { targets: [] }, testRuns: { items: [] } }, gui: {} }, 'codeTargets'), null);
});

// gui.repair as /api/project and /api/overview send it (commands only; the GUI runs none).
const P = ' --project /app';
const repair = {
  check: `inspan repair --check${P}`, all: `inspan repair --draft-out repair.proposal.json --all${P}`, targets: 3,
  byPath: {
    'model/nodes/n_a.json': { name: 'repair', command: `inspan repair model/nodes/n_a.json${P}` },
    'model/nodes/n_b.json': { name: 'rewrite', command: `inspan repair --draft-out repair.proposal.json model/nodes/n_b.json${P}` },
    'model/nodes/n_c.json': { reason: 'the Node was permanently erased' },
    'model/nodes/n_d copy.json': { name: 'discard', command: `inspan repair --discard 'model/nodes/n_d copy.json' --out repair.prepared.json${P}` },
  },
  states: { 'model/nodes/n_a.json': 'edited', 'model/nodes/n_b.json': 'unrecorded', 'model/nodes/n_c.json': 'journaled',
    'model/nodes/n_d copy.json': 'unrecorded' },
  missing: [],
};

test('each broken record gets its restore, its rewrite, its discard, or the reason no route repairs it', () => {
  assert.equal(repairFor(repair, 'model/nodes/n_a.json').name, 'repair', 'route 1 first');
  assert.match(repairFor(repair, 'model/nodes/n_b.json').command, /--draft-out repair\.proposal\.json model\/nodes\/n_b\.json/,
    'route 2 only: the draft command');
  assert.deepEqual(Object.keys(repairFor(repair, 'model/nodes/n_c.json')), ['reason'], 'no command without a route');
  assert.equal(repairFor(repair, 'model/nodes/n_d copy.json').name, 'discard', 'a duplicate-id copy: its discard');
  assert.equal(repairFor(repair, 'model/edges/e_x.json'), null, 'no report for that file');
  assert.equal(repairFor(null, 'model/nodes/n_a.json'), null, 'valid model or no report');
});

test('the card closes with the one command for every broken record, then --check', () => {
  assert.deepEqual(repairCommands(repair).map(([name]) => name), ['all', 'check']);
  assert.deepEqual(repairCommands({ ...repair, all: null }), [['check', repair.check]], 'no single command covers them');
  assert.deepEqual(repairCommands(null), [], 'a valid model has no repair commands');
  assert.equal(othersToRepair(repair), 2);
  assert.equal(othersToRepair({ targets: 1 }), 0, 'the only broken record');
  assert.equal(othersToRepair({ targets: null }), 0, 'no report');
});

test('every cause inspan repair --check reports has a label in both languages', async () => {
  const { S: EN } = await import('../strings.en.mjs');
  const { S: KO } = await import('../strings.ko.mjs');
  // model_repair: invalid_json, schema, duplicate_id, duplicate_key, and duplicate_path (one file, several Artifacts).
  for (const cause of ['invalid_json', 'schema', 'duplicate_id', 'duplicate_key', 'duplicate_path']) {
    assert.ok(EN.broken.cause[cause], `en: ${cause}`);
    assert.ok(KO.broken.cause[cause], `ko: ${cause}`);
  }
});
