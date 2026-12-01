// Display fixes found on a Scanner-sized project: suggested bindings,
// readable status words, local dates, table columns, lane labels and overflow marks.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { tableColumns } from '../content.mjs';
import { exportName, localDate } from '../docs.mjs';
import { overflowSides } from '../dom.mjs';
import { harnessStages } from '../harness.mjs';
import { confirmedLabel } from '../overview.mjs';
import { splitRef } from '../source.mjs';
import { arrowLayout, fitText, laneGap } from '../steps.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';

test('coverage labels say how many are confirmed when suggested bindings are counted too', () => {
  assert.equal(confirmedLabel('Nodes with implements', 0, 1), 'Nodes with implements · 0 confirmed');
  assert.equal(confirmedLabel('Nodes with implements', 1, 1), 'Nodes with implements');
  assert.equal(confirmedLabel('Nodes with implements', undefined, 1), 'Nodes with implements', 'an older payload');
  const line = en.S.ov.ladder.code(614, 0, 2, 1, 1, 0, 0, 0);
  assert.match(line, /features with tests 1\/1 \(0 confirmed\)/);
  assert.doesNotMatch(en.S.ov.ladder.code(3, 1, 2, 1, 1, 0, 1, 1), /confirmed/);
});

test('harness figures read as words: no "drift drift", no fraction of unrelated counts, status values translated', () => {
  const overview = {
    project: { approvalMode: 'balanced' }, counts: { nodes: 6, edges: 3 }, validation: { status: 'passed' },
    implementation: { artifacts: { files: 614, units: 0 }, drift: { status: 'drift' },
      coverage: { withImplements: 0, withConfirmedImplements: 0, implementationNodes: 2, specsWithPassingRun: 0, specNodes: 1 } },
  };
  const by = Object.fromEntries(harnessStages({ overview, status: null, history: null, bulk: null }).map((s) => [s.id, s]));
  assert.equal(by.code.value, 614);
  assert.equal(by.code.of, undefined, 'the file count is not shown over the Node count');
  for (const S of [en.S, ko.S]) {
    const stage = S.harness.stage;
    assert.doesNotMatch(stage.verify.sub(by.verify), /drift drift/);
    assert.doesNotMatch(stage.approval.sub(by.approval), /mode balanced/);
    assert.doesNotMatch(stage.model.sub(by.model), /passed/);
    assert.match(stage.code.sub(by.code), /0\/2/);
  }
  assert.equal(en.S.harness.stage.verify.sub({ drift: 'not_checked' }), 'specs with a passing run · drift not checked');
  assert.equal(en.S.harness.stage.verify.sub({ drift: 'odd' }), 'specs with a passing run · drift odd', 'an unknown value stays readable');
  assert.equal(ko.S.harness.stage.approval.sub({ mode: 'strict' }), '사람 승인 · 엄격 모드');
  assert.equal(en.S.harness.stage.approval.sub({ mode: 'balanced' }), 'approved · balanced mode');
  assert.equal(ko.S.harness.stage.model.sub({ edges: 3, broken: 0, validation: 'passed' }), 'Edge 3 · 구조 검증 통과');
  assert.match(en.S.harness.stage.code.sub({ units: 0, covered: 1, confirmed: 0, nodes: 2 }), /1\/2 \(0 confirmed\)/);
});

test('one Node resting on the whole flow takes a singular verb', () => {
  assert.equal(en.S.steps.noStepLinks(1), 'No link points at this step. The Node resting on the whole flow is under Whole flow.');
  assert.equal(en.S.steps.noStepLinks(3), 'No link points at this step. The 3 Nodes resting on the whole flow are under Whole flow.');
  assert.equal(en.S.steps.noStepLinks(0), 'No link points at this step.');
});

test('the default file name uses the local calendar date, like the saved times', () => {
  const late = new Date(2026, 10, 8, 3, 49); // local 2026-11-08 03:49, whatever the zone
  assert.equal(localDate(late), '2026-11-08');
  assert.equal(localDate(new Date(2026, 0, 2, 0, 0)), '2026-01-02');
  assert.equal(exportName({ path: '/tmp/out/a.html', name: 'a.html' }), 'a.html');
  assert.equal(exportName({ path: 'design/docs/a.html' }), 'design/docs/a.html', 'an older server sends no name');
});

test('object-array tables lead with the step name, then who and what, then the rest', () => {
  const steps = [{ person: 'admin', result: 'planned', step: 'Register', system: '' }, { person: 'worker', result: 'done', step: 'Inspect', extra: 1 }];
  assert.deepEqual(tableColumns(steps), ['step', 'person', 'system', 'result', 'extra']);
  assert.deepEqual(tableColumns([{ condition: 'ok', to: 'b', from: 'a' }]), ['from', 'to', 'condition']);
  assert.deepEqual(tableColumns([{ b: 1, a: 2 }]), ['b', 'a'], 'other keys keep their order');
});

test('cited references split into their ID and the rest of the line', () => {
  assert.deepEqual(splitRef('scan:sf_9e6ea9fb4ca15909 FLOW-1 전제 조건'), { id: 'scan:sf_9e6ea9fb4ca15909', text: 'FLOW-1 전제 조건' });
  assert.deepEqual(splitRef('scan:f_1'), { id: 'scan:f_1', text: '' });
});

test('state-machine lanes label their arrows and widen the gap only when a neighbour arrow has a condition', () => {
  const machine = { source: 'transitions', states: ['planned', 'in_progress', 'done', 'cancelled'], transitions: [
    { path: 't0', from: 'planned', to: 'in_progress', condition: '작업 생성' }, { path: 't1', from: 'planned', to: 'cancelled', condition: 'delete' }] };
  assert.ok(laneGap(machine) > 34);
  assert.equal(laneGap({ ...machine, transitions: [machine.transitions[1]] }), 34, 'an arc label needs no wider gap');
  assert.equal(laneGap({ source: 'steps', steps: [{}, {}] }), 34);
  const laid = arrowLayout({ ...machine, steps: machine.states.map((label, i) => ({ path: `/content/states/${i}`, label })) }, 60);
  const next = laid.paths.get('t0').label;
  assert.deepEqual([next.x, next.room], [156 + 48, 90]);
  assert.ok(next.y > laid.top && next.y < laid.top + 30, 'above the straight arrow');
  const jump = laid.paths.get('t1').label;
  assert.ok(jump.y > 0 && jump.y < laid.top, 'inside the room above the stations');
  const back = arrowLayout({ source: 'transitions', states: ['a', 'b', 'c'], transitions: [{ path: 't0', from: 'c', to: 'a', condition: 'undo' }] }, 60);
  assert.ok(back.paths.get('t0').label.y > back.top + 60, 'below the stations');
  assert.equal(fitText('short', 90), 'short');
  assert.ok(fitText('a much longer condition than the gap holds', 60).endsWith('…'));
  assert.ok(fitText('입고 삭제(취소) 후 재등록', 40).length < 8);
});

test('a scrolled box marks the edges that hide content', () => {
  assert.deepEqual(overflowSides(0, 1296, 980), { left: false, right: true });
  assert.deepEqual(overflowSides(316, 1296, 980), { left: true, right: false });
  assert.deepEqual(overflowSides(100, 1296, 980), { left: true, right: true });
  assert.deepEqual(overflowSides(0, 980, 980), { left: false, right: false });
});

test('narrow panels wrap the tab row and the list header instead of clipping them', () => {
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  assert.match(css, /\.tabs \{[^}]*flex-wrap: wrap/);
  assert.match(css, /\.colhead \{[^}]*flex-wrap: wrap/);
  assert.match(css, /\.more-right \{[^}]*mask-image/);
  assert.match(css, /\.slabel \{[^}]*pointer-events: auto/, 'transition labels take the pointer for their tooltip');
});

test('a cut name of an Overview row is cut inside its button, so the cell never clips the button\'s focus ring (page-truth-2)', () => {
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  assert.match(css, /\.ovrows td \{[^}]*overflow: hidden/, 'the cell clips what runs past it');
  assert.match(css, /\.ovrows td button\.link \{[^}]*display: inline-block;[^}]*max-width: 100%;[^}]*overflow: hidden;[^}]*text-overflow: ellipsis/);
});
