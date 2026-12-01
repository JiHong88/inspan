import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { conflictParts, conflictStates, foldDefault, foldKeys, groupTransitions, humanize, isStateMachine, keyLabel, renderContent, sectionPreview, shape, sortedKeys } from '../content.mjs';
import { S } from '../i18n.mjs';
import { installDom } from './fake-dom.mjs';

test('values are drawn by shape', () => {
  assert.equal(shape('todo'), 'scalar');
  assert.equal(shape(120), 'scalar');
  assert.equal(shape('x'.repeat(81)), 'text');
  assert.equal(shape(['todo', 'in_progress']), 'tags');
  assert.equal(shape(['공백만 입력하면 생성하지 않는다.']), 'list');
  assert.equal(shape([{ from: 'a', to: 'b' }, { from: 'b', to: 'c', condition: 'ok' }]), 'table');
  assert.equal(shape([{ nested: { deep: 1 } }]), 'items');
  assert.equal(shape({ checked: 'done' }), 'object');
  assert.equal(shape([]), 'empty');
  assert.equal(shape([{}, {}]), 'items'); // each empty object shows as "none", not a blank table
  assert.equal(shape([{}, { a: 1 }]), 'table');
});

test('scalars come before lists and nested groups, keeping key order inside a group', () => {
  const content = { scenarios: ['a b'], defaultStatus: 'todo', checkboxBehavior: { checked: 'done' }, titleMaxLength: 120 };
  assert.deepEqual(sortedKeys(content, new Set()), ['defaultStatus', 'titleMaxLength', 'scenarios', 'checkboxBehavior']);
});

test('given, when, then read in that order although stored content is key-sorted', () => {
  const scenario = { actor: '출고 담당자', given: '할당된 주문이 있다', then: '웨이브가 생성된다', when: '웨이브 생성을 누른다' };
  assert.deepEqual(sortedKeys(scenario, new Set()), ['actor', 'given', 'when', 'then']);
  assert.deepEqual(sortedKeys({ then: 'c', when: 'b', zone: 'A' }, new Set()), ['when', 'then', 'zone'], 'two of the three');
  assert.deepEqual(sortedKeys({ then: 'c', note: 'n' }, new Set()), ['then', 'note'], 'one alone keeps its place');
  // A long "given" is prose and a "then" list is a list: the three still stay together, after the scalars.
  const mixed = { given: '가'.repeat(120), priority: 'high', then: ['재고가 차감된다', '출고 지시가 생긴다'], when: '확정한다' };
  assert.deepEqual(sortedKeys(mixed, new Set()), ['priority', 'given', 'when', 'then']);
  assert.deepEqual(sortedKeys(scenario, new Set(['given'])), ['actor', 'when', 'then'], 'a skipped key is not listed');
});

test('state machines are recognized and transitions grouped by start state', () => {
  const machine = { states: ['todo', 'done'], transitions: [
    { from: 'todo', to: 'done', condition: 'same' }, { from: 'todo', to: 'archived', condition: 'same' },
    { from: 'done', to: 'todo', condition: 'reopen' }, { from: 'done', to: 'done', condition: 'again' }] };
  assert.equal(isStateMachine(machine), true);
  assert.equal(isStateMachine({ states: ['a'], transitions: [{ to: 'b' }] }), false);
  const [todo, done] = groupTransitions(machine.transitions);
  assert.deepEqual(todo, { from: 'todo', targets: [{ to: 'done', detail: null }, { to: 'archived', detail: null }],
    shared: { condition: 'same' } });
  assert.equal(done.shared, null);
  assert.deepEqual(done.targets.map((t) => t.detail), [{ condition: 'reopen' }, { condition: 'again' }]);
});

// Same cases as HUMANIZE_CASES in tests/test_view_renderer.py, so the GUI and the document agree.
const HUMANIZE_CASES = [
  ['caseWorkFirstStep', 'Case work first step'], ['userConfirmed', 'User confirmed'], ['open', 'Open'],
  ['HTTPServer', 'HTTP server'], ['userID', 'User ID'], ['snake_case-key', 'Snake case key'], ['URL', 'URL'],
  ['v2Api', 'V2 api'], ['별일', '별일'], ['a.b', 'a.b'], ['<x>', '<x>'],
];

test('unknown keys get a humanised label; known keys keep their translation', () => {
  for (const [key, label] of HUMANIZE_CASES) assert.equal(humanize(key), label, key);
  assert.equal(keyLabel('steps', { steps: '단계' }), '단계');
  assert.equal(keyLabel('caseWorkFirstStep', {}), 'Case work first step');
  assert.equal(keyLabel('URL', {}), null); // nothing to add: the raw key is the label
  assert.equal(keyLabel('area', {}), null); // 'Area area' would repeat the word
});

test('a folded section says on one line how many entries it holds and how it starts', () => {
  assert.deepEqual(sectionPreview('rules', ['첫 규칙이다.', '둘째 규칙']), { count: 2, preview: '첫 규칙이다.' });
  assert.deepEqual(sectionPreview('allowed', ['todo', 'done']), { count: 2, preview: 'todo' });
  assert.deepEqual(sectionPreview('steps', [{ actor: '사용자', step: '입력한다' }, { step: '저장한다' }]), { count: 2, preview: '입력한다' },
    'a table row by its name column');
  assert.deepEqual(sectionPreview('rows', [{ zone: 'A', size: 3 }]), { count: 1, preview: 'A' }, 'no name column: the first column');
  assert.deepEqual(sectionPreview('items', [{ nested: { deep: 1 } }]), { count: 1, preview: '' });
  assert.deepEqual(sectionPreview('checkboxBehavior', { checked: 'done', unchecked: 'todo', extra: 1, more: 2 }),
    { count: 4, preview: `${S.contentKeys.checked}, ${S.contentKeys.unchecked}, extra` }, 'a key a label would only recase stays as it is');
  const long = sectionPreview('note', `${'가'.repeat(100)}  끝`);
  assert.deepEqual([long.count, long.preview.length, long.preview.endsWith('…')], [null, 80, true]);
  assert.deepEqual(sectionPreview('none', []), { count: 0, preview: '' });
});

test('the sections that fold, in drawing order; a single one starts open', () => {
  const machine = { description: 'd', states: ['a', 'b'], transitions: [{ from: 'a', to: 'b' }], rules: ['r'], owner: 'x' };
  assert.deepEqual(foldKeys(machine), ['states', 'rules'], 'the state machine first, then every key that is not a scalar');
  assert.deepEqual([...foldDefault(machine)], []);
  assert.deepEqual([...foldDefault({ description: 'd', rules: ['r'], owner: 'x' })], ['rules']);
  assert.deepEqual(foldKeys({ description: 'only' }), []);
  assert.deepEqual(foldKeys('text'), []);
});

// The folded sections of a view: [data-key, open, body drawn].
function drawn(view) {
  return view.querySelectorAll('details.csec').map((d) => [d.dataset.key, Boolean(d.open), d.querySelector('.cfbody').childElementCount > 0]);
}

test('a folded view keeps the description and scalars open and draws a section when it is first opened', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const content = { description: '할 일을 관리한다.', defaultStatus: 'todo', rules: ['공백만 입력하면 생성하지 않는다.'],
    states: ['todo', 'done'], transitions: [{ from: 'todo', to: 'done' }, { from: 'done', to: 'todo' }], checkboxBehavior: { checked: 'done' } };
  const toggled = [];
  const view = renderContent(content, { fold: true, onToggle: (key, on) => toggled.push([key, on]) });
  assert.equal(view.querySelector('p.lead').textContent, '할 일을 관리한다.');
  assert.equal(view.querySelector('dl.cgrid dd').textContent, 'todo', 'scalars stay in sight');
  assert.deepEqual(drawn(view), [['states', false, false], ['rules', false, false], ['checkboxBehavior', false, false]]);
  assert.equal(view.querySelector('details.csec summary').textContent, S.fold.machine(2, 2));
  const rules = view.querySelectorAll('details.csec')[1];
  assert.match(rules.querySelector('summary').textContent, /1공백만 입력하면/);
  rules.open = true;
  await rules.fire('toggle');
  assert.equal(rules.querySelector('.cfbody li').textContent, '공백만 입력하면 생성하지 않는다.');
  assert.deepEqual(toggled, [['rules', true]]);
  // A given set opens those sections at once (the panel keeps one per Node).
  const reopened = renderContent(content, { fold: true, open: new Set(['states', 'checkboxBehavior']) });
  assert.deepEqual(drawn(reopened), [['states', true, true], ['rules', false, false], ['checkboxBehavior', true, true]]);
  assert.equal(reopened.querySelectorAll('.transitions li').length, 2);
});

test('the unfolded view (the Review tab) draws every section open, without <details>', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const view = renderContent({ description: 'd', rules: ['a'], checkboxBehavior: { checked: 'done' } });
  assert.equal(view.className, 'structured');
  assert.deepEqual([view.querySelectorAll('details').length, view.querySelectorAll('section.csec > h5').length], [0, 2]);
});

test('open conflict records are drawn first as their own block; resolved ones fold; other shapes are counted', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const open = { id: 'cf_stock', status: 'open', topic: 'Available stock', path: '/content/formula', nodeIds: ['n_other_01'],
    readings: [{ text: 'on hand - reserved + inbound', sources: ['art:src/Stock.java'], inContent: true }, { text: 'on hand - reserved', sources: ['sec_01'] }] };
  const done = { id: 'cf_done', status: 'resolved', topic: 'Rounding', readings: [{ text: 'up', sources: ['a'] }, { text: 'down', sources: ['b'] }],
    resolution: { text: 'down', sources: ['person'] } };
  const value = [open, done, 'a note in prose'];
  assert.deepEqual([conflictParts(value).open.length, conflictParts(value).resolved.length, conflictParts(value).malformed], [1, 1, 1]);
  const content = { description: 'd', formula: 'on hand - reserved + inbound', rules: ['r'], 'x-conflicts': value, 'x-notes': ['kept'] };
  const view = renderContent(content, { fold: true });
  const block = view.firstChild;
  assert.equal(block.className, 'cconflicts', 'the block comes before the description');
  assert.equal(block.querySelector('h5').textContent, S.conflicts.title(1));
  assert.equal(block.querySelector('.cconflict .cpath').textContent, '/content/formula');
  assert.equal(block.querySelector('.creading.here .chere').textContent, S.conflicts.inContent);
  assert.equal(block.querySelector('details.cresolved summary').textContent, S.conflicts.resolved(1));
  assert.equal(block.querySelector('.cmalformed').textContent, S.conflicts.malformed(1));
  assert.ok(!foldKeys(content).includes('x-conflicts'), 'not folded among the other keys');
  assert.ok(foldKeys(content).includes('x-notes'), 'other annotation keys stay where they were');
  assert.equal(renderContent({ description: 'd', 'x-conflicts': 'prose' }, { fold: true }).querySelector('.cconflicts'), null, 'a value that is not a list is drawn as any other key');
});

test('the content view reads each conflict entry as Core does (conflict-cases.json)', (t) => {
  const { cases } = JSON.parse(readFileSync(new URL('./conflict-cases.json', import.meta.url), 'utf8'));
  for (const { name, value, states } of cases) assert.deepEqual(conflictStates(value), states, name);
  const dom = installDom();
  t.after(dom.remove);
  // One reading only: Core reads it malformed, so the block counts it and draws no open conflict.
  const single = [{ id: 'cf_a', status: 'open', topic: 't', readings: [{ text: 'a', sources: ['x'] }] }];
  const block = renderContent({ description: 'd', 'x-conflicts': single }, { fold: true }).querySelector('.cconflicts');
  assert.equal(block.dataset.open, '0');
  assert.equal(block.querySelector('.cmalformed').textContent, S.conflicts.malformed(1));
});
