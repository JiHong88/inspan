// The Connections tab's screen (focus.mjs) on the stand-in DOM, against a server that answers as
// focus-contract.json says and faults every request, value and field read the contract does not name.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { CODE_ORDER, CRUMBS, GROUP_ORDER, LADDER_ROWS, PAGE, PAGE_FOLDERS, ROWS, SCREEN_ROWS, TRAIL_MAX, closedRows, crumbs, cutWords, focusAddress, isBackKey, isFocusAddress, leftOver, pageRows,
  parseFocusRoute, sameTrail, sideGroups, trailBack, trailOfState, trailStart, trailWalk, verdictLine, viaOf, viaText } from '../focus.mjs';
import { headed, pageDrawn } from '../focus-rules.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { flushFocus, settled } from './fake-dom.mjs';
import { CONTRACT, sample } from './focus-contract.mjs';
import { ALONE, CUT, FULL_ID, RECENT, ROWLESS, SUGGESTED, WHOLE, bindings, entryOf, key, mount, model, nodeRows } from './focus-standin.mjs';

const UX = WHOLE.result.target.id; // UX-011: three groups on the left, four on the right
const API = 'n_api_order'; // API-001, the first row of UX-011's group L4
const node = (hash) => `#focus/node/${hash}`;
const texts = (els) => els.map((el) => el.textContent);
const rowsOf = (group) => [...group.querySelectorAll('.fx-rows li')];
const marksOf = (page) => texts(page.all('.fx-mark'));
// Two elements are compared by identity and named in the message. assert.equal would print both trees of
// the stand-in DOM when they differ, which on a screen with an open group never comes to an end.
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.className ? `.${el.className.split(' ').join('.')}` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);

test('the numbers of this screen are the contract\'s: rows, page, groups, the order of the groups and the addresses', () => {
  const { values } = CONTRACT;
  assert.equal(ROWS, values.rows);
  assert.equal(PAGE, values.page);
  assert.equal(PAGE_FOLDERS, values.folderMax.focus);
  assert.deepEqual(GROUP_ORDER, values.groups);
  assert.deepEqual(CODE_ORDER, values.codeRelations);
  assert.equal(GROUP_ORDER.up.length + GROUP_ORDER.down.length, values.groupsMax);
  assert.equal(focusAddress(null), values.addresses.tab);
  assert.equal(focusAddress('n_abc'), values.addresses.node.replace('{id}', 'n_abc'));
  // The most the screen draws: 19 closed groups of 6 rows and one open group of 50 rows under 6 folder heads,
  // and beside them the card's two ladders in short, 3 rows a direction:
  // they count in the 170 too, so the last closed groups give up their 6 rows while a code group is open.
  assert.equal((values.groupsMax - 1) * ROWS + PAGE + PAGE_FOLDERS, 170);
  assert.equal(LADDER_ROWS, 6);
  assert.equal(SCREEN_ROWS, 170);
});

test('an address of the tab names its start, a Node with its lens, a file, or something the screen cannot show; no other text reaches a request', () => {
  assert.deepEqual(parseFocusRoute([]), { kind: 'start' });
  assert.deepEqual(parseFocusRoute(['']), { kind: 'start' }, '#focus/');
  assert.deepEqual(parseFocusRoute(['node', 'n_ux_outbound']), { kind: 'node', id: 'n_ux_outbound', lens: 'connections' });
  assert.deepEqual(parseFocusRoute(['node', 'n_ux_outbound', '']), { kind: 'node', id: 'n_ux_outbound', lens: 'connections' });
  assert.deepEqual(parseFocusRoute(['node', 'n_ux_outbound', 'down']), { kind: 'node', id: 'n_ux_outbound', lens: 'down' });
  assert.deepEqual(parseFocusRoute(['node', 'n_ux_outbound', 'up', '']), { kind: 'node', id: 'n_ux_outbound', lens: 'up' });
  assert.deepEqual(parseFocusRoute(['rule', 'n_rule_api']), { kind: 'node', id: 'n_rule_api', lens: 'scope' }, 'a rule\'s address is the Node at the Rule scope lens');
  assert.deepEqual(parseFocusRoute(['file', 'a_file']), { kind: 'file', id: 'a_file' });
  assert.deepEqual(parseFocusRoute(['file', 'a_file', '']), { kind: 'file', id: 'a_file' });
  assert.deepEqual(parseFocusRoute(['file', 'n_ux_outbound']), { kind: 'file', id: 'n_ux_outbound' }, 'whether an id is a file\'s is the server\'s to say (404)');
  for (const parts of [['node'], ['node', ''], ['node', 'ab'], ['node', 'a b c'], ['node', '../x'], ['node', 'n_x', 'group'], ['doc', 'x'], ['n_ux_outbound'],
    ['node', 'x'.repeat(81)], ['node', 'n_x', 'connections'], ['node', 'n_x', 'scope'], ['node', 'n_x', 'DOWN'], ['node', 'n_x', 'down', 'up'], ['node', 'n_x', '', 'down'],
    ['file'], ['file', 'a_'], ['file', 'a b'], ['file', `a_${'0'.repeat(79)}`], ['file', 'a_file', 'L4'], ['rule'], ['rule', 'x y'], ['rule', 'n_rule_api', 'scope']]) {
    assert.deepEqual(parseFocusRoute(parts), { kind: 'unshowable' }, parts.join('/'));
  }
  assert.ok(isFocusAddress('#focus') && isFocusAddress('#focus/node/n_x') && isFocusAddress('#focus/'));
  assert.ok(!isFocusAddress('#focused') && !isFocusAddress('#flow') && !isFocusAddress('') && !isFocusAddress('#review/node/n_x'));
});

test('the path walked: a walk adds a step with its relation and direction, a step back cuts it, and it is kept at 20 steps', () => {
  const a = { id: 'n_aaa', key: 'A-1', title: 'A', layer: 'L1' };
  const b = { id: 'n_bbb', key: 'B-1', title: 'B', layer: 'L2', type: 'depends_on' };
  const c = { id: 'n_ccc', key: 'C-1', title: 'C', layer: 'L0', type: 'related_to' };
  let trail = trailStart(a);
  assert.deepEqual(trail, [{ id: 'n_aaa', key: 'A-1', title: 'A', layer: 'L1', via: null }]);
  trail = trailWalk(trail, b, viaOf('down', 'L2', b.type));
  trail = trailWalk(trail, c, viaOf('up', 'related_to', c.type));
  trail = trailWalk(trail, a, viaOf('up', 'L1', 'implements'));
  assert.deepEqual(trail.map((step) => step.via), [null, { type: 'depends_on', dir: 'down' }, { type: 'related_to', dir: 'both' }, { type: 'implements', dir: 'up' }]);
  // The arrow points at the Node that is rested on: B depends on A, A implements what it walked to.
  assert.deepEqual(trail.slice(1).map((step) => viaText(step.via)), ['←depends_on', '↔related_to', 'implements→']);
  assert.deepEqual(trailBack(trail, 1).map((step) => step.id), ['n_aaa', 'n_bbb']);
  assert.deepEqual(trailBack(trail, 0).map((step) => step.id), ['n_aaa']);
  assert.ok(sameTrail(trail, structuredClone(trail)));
  assert.ok(!sameTrail(trail, trailBack(trail, 2)) && !sameTrail(trailStart(a), trailStart(b)));
  assert.ok(!sameTrail(trailWalk(trailStart(a), b, viaOf('down', 'L2', 'depends_on')), trailWalk(trailStart(a), b, viaOf('up', 'L2', 'depends_on'))), 'the same Nodes by another relation');
  let long = trailStart(a);
  for (let step = 0; step < 30; step += 1) long = trailWalk(long, step % 2 ? a : b, viaOf('down', 'L2', 'depends_on'));
  assert.equal(long.length, TRAIL_MAX);
  assert.equal(TRAIL_MAX, 20);
  assert.ok(long[0].via, 'the oldest steps went: the first one left was walked to');
  // What the path shows: the last 5 steps, the older ones folded into one button.
  assert.deepEqual(crumbs(long), { folded: TRAIL_MAX - CRUMBS, steps: long.slice(-CRUMBS).map((step, at) => ({ step, index: TRAIL_MAX - CRUMBS + at })) });
  assert.equal(crumbs(long, { unfolded: true }).steps.length, TRAIL_MAX);
  assert.equal(crumbs(trail).folded, 0);
  // The path a history entry keeps is taken only when it is one, and one to the Node of the address.
  const kept = { focus: { trail: structuredClone(trail) } };
  assert.deepEqual(trailOfState(kept, 'n_aaa'), trail);
  assert.equal(trailOfState(kept, 'n_bbb'), null, 'a path that ends at another Node');
  for (const state of [null, undefined, 7, 'x', {}, { focus: null }, { focus: {} }, { focus: { trail: [] } }, { focus: { trail: 'n_aaa' } }, { focus: { trail: [null] } },
    { focus: { trail: [{ id: 'a b' }] } }, { focus: { trail: [{ id: 'n_aaa', via: { type: 'x', dir: 'sideways' } }] } },
    { focus: { trail: Array.from({ length: TRAIL_MAX + 1 }, () => ({ id: 'n_aaa' })) } }]) {
    assert.equal(trailOfState(state, 'n_aaa'), null, JSON.stringify(state));
  }
  assert.deepEqual(trailOfState({ focus: { trail: [{ id: 'n_aaa', key: 7, title: {}, extra: 'x' }] } }, 'n_aaa'), [{ id: 'n_aaa', key: null, title: null, layer: null, via: null }],
    'only the fields of a step are taken, and only as text');
  assert.ok(isBackKey(key({ altKey: true })));
  for (const fields of [{}, { altKey: true, ctrlKey: true }, { altKey: true, shiftKey: true }, { altKey: true, metaKey: true }, { altKey: true, key: 'ArrowRight' }]) {
    assert.ok(!isBackKey(key(fields)), JSON.stringify(fields));
  }
});

test('the verdict line shows the server\'s numbers and marks as they came; the page counts nothing', async (t) => {
  // Numbers no group of the answer adds up to: what comes out is what went in.
  const odd = { bindings: { implements: { confirmed: 41, suggested: 3 }, verifies: { confirmed: 0, suggested: 17 }, follows: { confirmed: 2, suggested: 0 }, deviates: { confirmed: 9, suggested: 9 } },
    suggestedOnly: true, isolated: false, expects: { implements: true, verifies: true }, missing: ['verifies'], conditioned: 2 };
  assert.deepEqual(verdictLine(odd), { counts: [{ relation: 'implements', confirmed: 41, suggested: 3 }, { relation: 'verifies', confirmed: 0, suggested: 17 },
    { relation: 'follows', confirmed: 2, suggested: 0 }, { relation: 'deviates', confirmed: 9, suggested: 9 }], marks: ['suggestedOnly', 'missing'],
  expects: [{ name: 'implements', met: true }, { name: 'verifies', met: false }], conditioned: 2, disputed: 0 });
  assert.deepEqual(verdictLine({ ...odd, suggestedOnly: false, isolated: true, missing: [], expects: { implements: false, verifies: false } }).marks, ['isolated']);
  const disputed = verdictLine({ ...odd, disputed: 3 });
  assert.deepEqual([disputed.marks, disputed.disputed], [['suggestedOnly', 'missing', 'disputed'], 3], 'open conflict records: a mark with their number');
  assert.deepEqual(verdictLine({ ...odd, expects: { implements: false, verifies: false }, missing: [] }).expects, [], 'a Node Core expects no code of has no expectation listed');

  const page = mount(t);
  await page.open(node(UX));
  assert.deepEqual(texts(page.all('.fx-verdict .fx-vrel')), ['implements ●7 ◌27 confirmed, 2 suggested', 'verifies ●0 ◌20 confirmed, 2 suggested', 'follows ●0 ◌00 confirmed, 0 suggested',
    'deviates ●0 ◌00 confirmed, 0 suggested'], 'the four relations in the server\'s order, each ● confirmed ◌ suggested, and the same in words');
  assert.deepEqual(marksOf(page), [S.focus.disputed(2)], 'no mark the server did not set: two open conflict records name the sample\'s Node');
  assert.equal(page.root.querySelector('.fx-expect').textContent, `${S.focus.expects} ${S.focus.expect.implements.met}`);
  assert.equal(page.root.querySelector('.fx-cond').textContent, S.focus.conditioned(1));
  assert.equal(page.root.querySelector('.fx-left').textContent, `${S.focus.left} ${S.focus.leftItem.rejected(1)}`);
  const card = page.root.querySelector('.fx-target');
  assert.equal(card.querySelector('.meta').textContent, 'L3UX-011' + WHOLE.result.target.type + '◆ approved'.replace('◆ approved', `${{ draft: '◇', review: '◈', approved: '◆', deprecated: '✕' }[WHOLE.result.target.lifecycle]} ${S.focus.lifecycle[WHOLE.result.target.lifecycle]}`));
  assert.equal(page.title().textContent, WHOLE.result.target.title);
  assert.equal(card.style.props['--lc'], 'var(--layer-3)', 'the card carries the colour of the Node\'s layer');

  await page.open(node(SUGGESTED.result.target.id));
  assert.deepEqual(marksOf(page), [S.focus.marks.suggestedOnly, S.focus.marks.missing]);
  assert.equal(page.root.querySelector('.fx-expect').textContent, `${S.focus.expects} ${S.focus.expect.implements.missing}`);
  assert.equal(page.root.querySelector('.fx-left').textContent, `${S.focus.left} ${S.focus.leftItem.selfEdges(1)}`);

  await page.open(node(ALONE.result.target.id));
  assert.deepEqual(marksOf(page), [S.focus.marks.isolated, S.focus.marks.missing]);
  assert.equal(page.root.querySelector('.fx-none').textContent, S.focus.noGroups, 'a Node with no connection says so in words');
  assert.equal(page.all('.fx-group').length, 0);
  assert.equal(page.all('.fx-col').length, 0, 'and shows no empty column');
  assert.equal(page.root.querySelector('.fx-left').textContent, `${S.focus.left} ${[S.focus.leftItem.detached(1), S.focus.leftItem.brokenEdges(1), S.focus.leftItem.unreadableFiles(2)].join(' · ')}`);
  assert.deepEqual(leftOver({ rejected: 0, selfEdges: 0, detached: 0, brokenEdges: 0, unreadableFiles: 0 }), []);

  // A Node Core expects no code of says so: its zeros do not read as code that is missing.
  await page.open(node(ROWLESS.result.target.id));
  assert.deepEqual(ROWLESS.result.verdict.expects, { implements: false, verifies: false });
  assert.equal(page.root.querySelector('.fx-expect').textContent, S.focus.expectNone);
  assert.ok(!marksOf(page).includes(S.focus.marks.missing));
  page.done();
});

test('the tooltips of "suggested only" and "isolated" say the server\'s rule whole: no row and no line of the same card denies them', async (t) => {
  const titleOf = (page, mark) => page.all('.fx-mark').find((el) => el.textContent === S.focus.marks[mark]).getAttribute('title');
  const nodes = model();
  // Suggested only by Core's rule, beside a confirmed Edge: the Node at its other end is deprecated, which the rule does not count.
  nodes.set('n_half', entryOf({ target: { id: 'n_half', key: 'HALF-001', title: 'Rests on a retired Node', layer: 'L4', type: 'api', lifecycle: 'approved' },
    up: { L1: nodeRows('L1', 'depends_on', 1, 1) }, flags: { suggestedOnly: true } }));
  // Isolated beside a rejected Edge: the only Edge of the Node was turned down in review.
  const turned = entryOf({ target: { id: 'n_turned', key: 'TURN-001', title: 'Its only Edge was rejected', layer: 'L2', type: 'feature', lifecycle: 'draft' } });
  turned.answer.result.left.rejected = 1;
  nodes.set('n_turned', turned);
  const page = mount(t, { nodes });
  await page.open(node('n_half'));
  assert.deepEqual(marksOf(page), [S.focus.marks.suggestedOnly]);
  assert.equal(titleOf(page, 'suggestedOnly'), S.focus.markTitle.suggestedOnly, 'the title drawn is the string');
  const beside = page.group('up', 'L1');
  assert.equal(beside.querySelector('.fx-gcount').textContent, `●1 ◌1${S.focus.counts(1, 1)}`, 'the group beside the mark shows a confirmed Edge');
  assert.equal(beside.querySelector('.fx-line').className, 'fx-line solid');
  assert.equal(rowsOf(beside)[0].querySelector('.fx-st').textContent, '●');
  await page.open(node('n_turned'));
  assert.deepEqual(marksOf(page), [S.focus.marks.isolated]);
  assert.equal(titleOf(page, 'isolated'), S.focus.markTitle.isolated);
  assert.equal(page.root.querySelector('.fx-left').textContent, `${S.focus.left} ${S.focus.leftItem.rejected(1)}`, 'the same card says that a rejected Edge touches the Node');
  // The contract's own sample of an isolated Node: a detached Edge and a broken Edge record touch it.
  await page.open(node(ALONE.result.target.id));
  assert.deepEqual([ALONE.result.verdict.isolated, ALONE.result.left.detached, ALONE.result.left.brokenEdges], [true, 1, 1]);
  assert.equal(titleOf(page, 'isolated'), S.focus.markTitle.isolated);
  const line = page.root.querySelector('.fx-left').textContent;
  // What the words must hold, in both languages.
  const kindOf = (table, kind) => table.focus.leftItem[kind](1).replace(/\s*1$/, ''); // the line's name of that kind, without its number
  for (const [lang, table, qualified, gone] of [
    ['en', EN, /confirmed Edge to a Node that is not deprecated/, ['Every connection of this Node is still suggested', 'no confirmed Edge and no confirmed binding', 'No Edge touches this Node.']],
    ['ko', KO, /폐기되지 않은 Node와 잇는 확정 Edge/, ['이 Node의 연결은 모두 아직 제안입니다', '확정 Edge도 확정 바인딩도 없습니다', '이 Node에 닿는 Edge가 없습니다']]]) {
    const { suggestedOnly, isolated } = table.focus.markTitle;
    assert.match(suggestedOnly, qualified, `${lang}: the confirmed Edge that is missing is one to a Node that is not deprecated`);
    assert.match(suggestedOnly, lang === 'en' ? /suggested Edge/ : /제안 Edge/, `${lang}: and a suggested Edge is there`);
    assert.match(suggestedOnly, lang === 'en' ? /no confirmed binding/ : /확정 바인딩도 없/, `${lang}: and no confirmed binding`);
    // Every kind of Edge the line below the mark can list while the Node is isolated is named by the line's own words.
    for (const kind of ['rejected', 'detached', 'brokenEdges']) {
      assert.ok(isolated.includes(kindOf(table, kind)), `${lang}: "${kindOf(table, kind)}" is named as not counted in "${isolated}"`);
    }
    for (const old of gone) for (const title of [suggestedOnly, isolated]) assert.ok(!title.includes(old), `${lang}: the sentence "${old}" is gone`);
  }
  for (const kind of ['detached', 'brokenEdges']) assert.ok(line.includes(S.focus.leftItem[kind](1)) && S.focus.markTitle.isolated.includes(kindOf(EN, kind)), `${kind}: listed on the card and named by the tooltip`);
  page.done();
});

test('a group shows at most 6 rows and says how many more it has; the three columns hold the groups of each side in the contract\'s order', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  assert.deepEqual(page.all('.fx-group').map((el) => `${el.dataset.side}/${el.dataset.key}`), ['up/L1', 'up/L2', 'up/related_to', 'down/L4', 'down/L6', 'down/implements', 'down/verifies']);
  assert.deepEqual(texts(page.all('.fx-col > h4')), [S.focus.up, S.focus.down]);
  const cols = page.root.querySelector('.fx-cols');
  assert.deepEqual(cols.children.map((el) => el.className), ['fx-target', 'fx-col up', 'fx-col down'], 'the target stands first: a narrow window stacks them in this order');
  const l4 = page.group('down', 'L4');
  assert.equal(l4.querySelector('h5').textContent, 'L4 API');
  assert.equal(l4.querySelector('.fx-gcount').textContent, `●5 ◌2${S.focus.counts(5, 2)}`);
  assert.equal(l4.querySelector('.fx-gtypes').textContent, 'constrained_by 1 · depends_on 6', 'the counts by Edge type, as the server gave them');
  assert.equal(rowsOf(l4).length, 6);
  assert.deepEqual(texts(page.act('more', l4)), ['+1 ▸'], '7 rows, 6 shown');
  assert.equal(rowsOf(l4)[0].textContent, `●${S.edgeStatus.confirmed} API-001출고 지시 APIdepends_on`, 'a row: status by symbol and by a word, key, title, the Edge\'s type');
  assert.equal(l4.style.props['--lc'], 'var(--layer-4)');
  for (const [side, groupKey, rows] of [['up', 'L1', 2], ['up', 'L2', 1], ['up', 'related_to', 2], ['down', 'L6', 1]]) {
    assert.equal(rowsOf(page.group(side, groupKey)).length, rows);
    assert.deepEqual(page.act('more', page.group(side, groupKey)), [], `${side}/${groupKey} shows every row it has`);
  }
  assert.equal(page.group('up', 'related_to').querySelector('h5').textContent, S.focus.group.related);
  assert.equal(page.group('up', 'L1').querySelector('h5').textContent, 'L1 Business');
  assert.equal(page.group('down', 'L6').querySelector('h5').textContent, 'L6', 'a layer without a name is its key');
  // What the rule does with an answer that carries more rows than a closed group shows (the contract allows none).
  const many = { kind: 'nodes', total: 40, rows: Array.from({ length: 9 }, (_, at) => ({ id: `n_${at}` })) };
  assert.deepEqual(closedRows(many), { rows: many.rows.slice(0, 6), more: 34 });
  assert.deepEqual(closedRows({ kind: 'nodes', total: 80, rows: [] }), { rows: [], more: 80 });
  assert.deepEqual(closedRows({ kind: 'files', total: 9, folders: [{ path: 'a' }, { path: 'b' }] }), { rows: [{ path: 'a' }, { path: 'b' }], more: 0 });
  // A group the screen has less room for (fitRows) draws fewer rows and counts the rest in its +N; never more than 6.
  assert.deepEqual(closedRows(many, 2), { rows: many.rows.slice(0, 2), more: 38 });
  assert.deepEqual(closedRows(many, 0), { rows: [], more: 40 });
  assert.deepEqual(closedRows(many, 50), { rows: many.rows.slice(0, 6), more: 34 });
  assert.deepEqual(closedRows({ kind: 'files', total: 9, folders: [{ path: 'a' }, { path: 'b' }] }, 1), { rows: [{ path: 'a' }], more: 0 }, 'its foot opens every file');

  // An answer that was cut says so, carries fewer rows, and still counts whole.
  await page.open(node(CUT.result.target.id));
  assert.equal(page.root.querySelector('.fx-cut').textContent, [S.focus.cutRows(4), S.focus.cutChars(20), S.focus.cutWhole].join(' '));
  assert.equal(rowsOf(page.group('down', 'L2')).length, 4);
  assert.deepEqual(texts(page.act('more', page.group('down', 'L2'))), ['+56 ▸']);
  assert.equal(page.group('down', 'L2').querySelector('.fx-gcount').textContent, `●40 ◌20${S.focus.counts(40, 20)}`);
  await page.open(node(ROWLESS.result.target.id));
  assert.equal(page.root.querySelector('.fx-cut').textContent, [S.focus.cutRows(0), S.focus.cutWhole].join(' '));
  same(page.group('down', 'L3').querySelector('.fx-rows'), null);
  assert.deepEqual(texts(page.act('more', page.group('down', 'L3'))), ['+80 ▸']);
  assert.deepEqual(cutWords(null), []);
  page.done();
});

test('an opened group whose page the server cut to its byte cap says so under its rows; a whole page says nothing', async (t) => {
  const cut = sample('group', 'the rows of a layer group, their texts cut to fit').result.cut;
  assert.deepEqual(cut, { chars: 16 });
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('more', page.group('down', 'L4'))[0]);
  assert.equal(page.group('down', 'L4').querySelectorAll('.fx-cut').length, 0, 'a page that came whole');
  page.srv.pageCut = { chars: 48 }; // every text of the stand-in's pages is within 48 characters
  await page.open(node(FULL_ID));
  for (const [side, key] of [['up', 'L0'], ['up', 'related_to'], ['down', 'follows']]) {
    await page.press(page.act('more', page.group(side, key))[0]);
    const note = page.group(side, key).querySelector('.fx-cut');
    assert.deepEqual([note.textContent, note.getAttribute('role')], [S.focus.file.pageCut(48, 0), 'note'], `${side}/${key}: the words of a cut page`);
    assert.equal(page.group(side, key).querySelector('.fx-rows').contains(note), false, 'beside the rows, not one of them');
    assert.equal(page.all('.fx-group .fx-cut').length, 1, 'only the opened group says it');
  }
  assert.deepEqual([EN.focus.file.pageCut(16, 0), KO.focus.file.pageCut(16, 0)].map((words) => words.includes('16')), [true, true]);
  page.done();
});

test('the groups of a side are drawn in the contract\'s order whatever order they came in, the code groups after the layers', async (t) => {
  const shuffled = ['consumes', 'L6', 'implements', 'L0', 'deviates', 'follows', 'L3', 'verifies'].map((groupKey) => ({ key: groupKey }));
  assert.deepEqual(sideGroups('down', shuffled), { groups: ['L0', 'L3', 'L6', 'deviates', 'implements', 'verifies', 'follows', 'consumes'].map((groupKey) => ({ key: groupKey })), left: 0 });
  assert.deepEqual(sideGroups('up', [{ key: 'related_to' }, { key: 'L2' }, { key: 'implements' }]), { groups: [{ key: 'L2' }, { key: 'related_to' }], left: 1 },
    'a group that is none of that side is not drawn, and counted as left out');
  const page = mount(t);
  await page.open(node(FULL_ID));
  assert.deepEqual(page.all('.fx-col.down .fx-group').map((el) => el.dataset.key), ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'deviates', 'implements', 'verifies', 'follows', 'consumes']);
  assert.deepEqual(page.all('.fx-col.up .fx-group').map((el) => el.dataset.key), ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'related_to']);
  const code = page.group('down', 'implements');
  assert.equal(code.querySelector('h5').textContent, S.focus.group.code('implements'));
  assert.equal(code.querySelector('.fx-gtypes').textContent, S.focus.group.files(80));
  assert.equal(rowsOf(code).length, 6, 'the server\'s folder rows');
  assert.deepEqual(texts(page.act('more', code)), [S.focus.group.fileRows(80)]);
  assert.equal(code.querySelectorAll('button.fx-row').length, 0, 'a folder row is no control: only Node rows walk');
  page.done();
});

test('one group at a time is opened, in pages of 50 that the group route gives; the others keep their 6 rows', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  assert.deepEqual(page.srv.asked.at(-1), { path: `/api/focus/node/${FULL_ID}/group`, params: { side: 'down', group: 'L2', offset: 0, limit: 50 } });
  let open = page.group('down', 'L2');
  assert.equal(rowsOf(open).length, 50, 'the page takes the place of the 6 rows');
  assert.equal(open.querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 50, 60));
  assert.equal(open.querySelector('.fx-rows').getAttribute('aria-label'), S.focus.group.rows('L2', 1, 50, 60));
  assert.deepEqual(page.all('.fx-group.open').map((el) => el.dataset.key), ['L2']);
  assert.equal(page.act('prev', open)[0].getAttribute('aria-disabled'), 'true');
  assert.equal(page.act('next', open)[0].getAttribute('aria-disabled'), 'false');
  // The next page, and back.
  await page.press(page.act('next', open)[0]);
  open = page.group('down', 'L2');
  assert.deepEqual(page.srv.asked.at(-1).params, { side: 'down', group: 'L2', offset: 50, limit: 50 });
  assert.equal(rowsOf(open).length, 10);
  assert.equal(open.querySelector('.fx-pager .sub').textContent, S.focus.group.range(51, 60, 60));
  assert.equal(page.act('next', open)[0].getAttribute('aria-disabled'), 'true');
  const asked = page.srv.asked.length;
  await page.press(page.act('next', open)[0]);
  assert.equal(page.srv.asked.length, asked, 'past the last page nothing is asked');
  await page.press(page.act('prev', page.group('down', 'L2'))[0]);
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 50, 60));
  // Another group opens: the first one folds back to its 6 rows.
  await page.press(page.act('more', page.group('up', 'L5'))[0]);
  assert.deepEqual(page.all('.fx-group.open').map((el) => `${el.dataset.side}/${el.dataset.key}`), ['up/L5']);
  assert.equal(rowsOf(page.group('up', 'L5')).length, 9);
  assert.equal(rowsOf(page.group('down', 'L2')).length, 6);
  assert.deepEqual(texts(page.act('more', page.group('down', 'L2'))), ['+54 ▸']);
  // Folding gives the 6 rows back and asks nothing.
  const before = page.srv.asked.length;
  await page.press(page.act('close', page.group('up', 'L5'))[0]);
  assert.deepEqual(page.all('.fx-group.open'), []);
  assert.equal(rowsOf(page.group('up', 'L5')).length, 6);
  assert.equal(page.srv.asked.length, before);
  // A walk folds the open group too: the Node walked to starts with none open.
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  page.screen.start({ id: UX });
  await settled();
  assert.deepEqual(page.all('.fx-group.open'), []);
  page.done();
});

test('a page that comes back with no row, because the group got smaller, says that no row is here and states no range', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 50, 60));
  // The model changes: the group has 42 rows now. What is on screen is the older answer, so Next can still be pressed.
  page.srv.nodes.get(FULL_ID).pages['down/L2'].splice(42);
  await page.press(page.act('next', page.group('down', 'L2'))[0]);
  const open = page.group('down', 'L2');
  assert.deepEqual(page.srv.asked.at(-1).params, { side: 'down', group: 'L2', offset: 50, limit: 50 });
  assert.equal(rowsOf(open).length, 0, 'no row is shown');
  assert.equal(open.querySelector('.fx-pager .sub').textContent, S.focus.group.none(42), 'not "0–50 of 42": no row is here, and 50 is above the 42');
  assert.equal(page.act('prev', open)[0].getAttribute('aria-disabled'), 'false', 'the way back is there');
  assert.equal(page.act('next', open)[0].getAttribute('aria-disabled'), 'true');
  await page.press(page.act('prev', open)[0]);
  assert.equal(rowsOf(page.group('down', 'L2')).length, 42);
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 42, 42));
  page.done();
});

test('the largest answer with a group open stays within 170 rows and 20 lines, the 6 rows of the card\'s ladders counted', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  const ladder = () => page.all('.fx-ladder tbody tr').length;
  const rows = () => page.all('.fx-rows li').length + ladder();
  assert.equal(ladder(), LADDER_ROWS, 'both ladders in short: a row a number of a step, in each direction');
  assert.equal(page.all('.fx-group').length, 20);
  assert.equal(rows(), 20 * 6 + 6, 'closed: 6 rows a group');
  assert.equal(page.all('.fx-line').length, 20, 'one line a group');
  // A group of Nodes open: 19 groups of 6 and one page of 50, beside the ladders: 170, and every group keeps its rows.
  await page.press(page.act('more', page.group('down', 'L0'))[0]);
  assert.equal(rows(), 19 * 6 + 50 + 6);
  assert.equal(page.all('.fx-line').length, 20);
  // A code group open: its page of 50 file rows under the folder heads groups.mjs makes, 6 at most. With the
  // ladders that would be 176: the last closed groups draw 6 rows fewer and keep what opens them.
  await page.press(page.act('more', page.group('down', 'implements'))[0]);
  const open = page.group('down', 'implements');
  assert.equal(open.querySelectorAll('.fx-file').length, 50);
  assert.equal(open.querySelectorAll('.fx-fhead').length, 6, 'this page lies in 7 folders: 5 with a head of their own and one head for the rest');
  assert.equal(rows(), 170);
  assert.equal(rows(), SCREEN_ROWS);
  const result = page.srv.nodes.get(FULL_ID).answer.result;
  const fewer = [...page.all('.fx-group')].filter((group) => !group.classList.contains('open')).map((group) => {
    const answer = result[group.dataset.side].find((entry) => entry.key === group.dataset.key);
    return { group, given: closedRows(answer).rows.length - rowsOf(group).length };
  }).filter(({ given }) => given > 0);
  assert.equal(fewer.reduce((sum, { given }) => sum + given, 0), LADDER_ROWS, 'the groups give up the ladder rows, no more');
  assert.deepEqual(fewer.map(({ group }) => `${group.dataset.side}/${group.dataset.key}`), ['down/consumes'], 'the last group of the screen');
  for (const { group } of fewer) assert.equal(page.act('more', group).length, 1, 'what opens its rows stays');
  assert.equal(page.all('.fx-line').length, 20);
  assert.equal(page.all('.fx-group.open').length, 1);
  // Folded, every group draws its rows again.
  await page.press(page.act('close', open)[0]);
  assert.equal(rows(), 20 * 6 + 6);
  assert.deepEqual(page.all('.fx-group.open'), []);
  // The rule itself, on a page that would make more: never more than 50 rows, never more than 6 heads.
  const wide = pageRows({ kind: 'files', files: bindings('implements', 'src', 60, 2) });
  assert.equal(wide.files.length, 6);
  assert.equal(wide.files.reduce((sum, group) => sum + group.rows.length, 0), 50);
  assert.equal(pageRows({ kind: 'nodes', rows: nodeRows('L2', 'depends_on', 70, 0) }).rows.length, 50);
  page.done();
});

test('a page of files the server cut is drawn flat: its paths, cut to their end, make no "…" folder and no two files one', async (t) => {
  // Cut paths keep their end: two files that differ only in their start can read the same, and "…" is no folder.
  const rows = bindings('implements', 'src', 3, 2).map((row, at) => ({ ...row, path: `…/f${at % 2}/file.py` }));
  const whole = pageRows({ kind: 'files', files: rows, cut: null }).files;
  assert.ok(whole.some((group) => group.path.startsWith('…')), 'split into folders, the cut paths would name a "…" folder');
  const flat = pageRows({ kind: 'files', files: rows, cut: { chars: 16 } }).files;
  assert.equal(flat.length, 1);
  assert.deepEqual(flat[0].rows, rows, 'every row, in the server\'s order');
  assert.equal(headed(flat[0]), false, 'under no head');
  assert.equal(pageDrawn({ kind: 'files', files: rows, cut: { chars: 16 } }), rows.length);
  assert.deepEqual(pageRows({ kind: 'files', files: [], cut: { chars: 16 } }).files, []);
  const page = mount(t);
  await page.open(node(FULL_ID));
  const opened = async () => {
    await page.press(page.act('more', page.group('down', 'follows'))[0]);
    return page.group('down', 'follows');
  };
  page.srv.pageCut = { chars: 48 };
  const open = await opened();
  const sent = page.srv.nodes.get(FULL_ID).pages['down/follows'].slice(0, PAGE);
  assert.equal(open.querySelectorAll('.fx-fhead').length, 0, 'a cut page: no folder head');
  assert.deepEqual(texts([...open.querySelectorAll('.fx-file > .fx-path')]), sent.map((row) => row.path), 'each row with the path the server sent');
  await page.press(page.act('close', open)[0]);
  page.srv.pageCut = null;
  assert.ok((await opened()).querySelectorAll('.fx-fhead').length > 0, 'the same rows of a whole page: under folder heads');
  page.done();
});

test('a code group opens into file rows under their folders: path and unit name, never a line or a content', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  const closed = page.group('down', 'implements');
  assert.deepEqual(rowsOf(closed).map((li) => li.querySelector('.fx-path').textContent), WHOLE.result.down.find((group) => group.key === 'implements').folders.map((row) => row.path));
  assert.equal(rowsOf(closed)[0].textContent, `frontend/src/features/outbound/hooks${S.focus.group.files(2)}●2 ◌0${S.focus.counts(2, 0)}`);
  await page.press(page.act('more', closed)[0]);
  const open = page.group('down', 'implements');
  assert.equal(open.querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 9, 9));
  const files = [...open.querySelectorAll('.fx-file')];
  assert.equal(files.length, 9, 'one row a binding');
  const served = page.srv.nodes.get(UX).pages['down/implements'].map((row) => row.path);
  const drawn = files.map((li) => li.getAttribute('title')); // each row carries its whole path
  assert.deepEqual([...drawn].sort(), [...served].sort(), 'every binding of the page, once');
  let head = null;
  const byHead = new Map();
  for (const li of rowsOf(open)) {
    if (li.classList.contains('fx-fhead')) head = li.querySelector('.fx-path').textContent;
    else byHead.set(li.classList.contains('in') ? head : li, [...(byHead.get(li.classList.contains('in') ? head : li) || []), li.getAttribute('title')]);
  }
  for (const [folder, paths] of byHead) {
    assert.deepEqual(paths, served.filter((path) => paths.includes(path)).filter((path, at, all) => all.indexOf(path) === at || paths.filter((p) => p === path).length > 1).slice(0, paths.length),
      'under a folder the rows keep the server\'s order');
    if (typeof folder === 'string') for (const path of paths) assert.ok(path.startsWith(`${folder}/`), `${path} is under its head ${folder}`);
  }
  // A row under a head is named below it; a row that has no head says its whole path.
  head = null;
  for (const li of rowsOf(open)) {
    if (li.classList.contains('fx-fhead')) head = li.querySelector('.fx-path').textContent;
    else assert.equal(li.querySelector('.fx-path').textContent, li.classList.contains('in') ? li.getAttribute('title').slice(head.length + 1) : li.getAttribute('title'));
  }
  assert.ok(open.querySelectorAll('.fx-file.in').length >= 2, 'some rows of this page stand under a head');
  assert.ok(texts(files).some((text) => text.includes('createOutboundOrder')), 'the unit a binding names');
  assert.ok(open.querySelectorAll('.fx-fhead').length >= 1 && open.querySelectorAll('.fx-fhead').length <= 6);
  for (const head of open.querySelectorAll('.fx-fhead')) assert.doesNotMatch(head.textContent, /\d+ files?|[●◌]/, 'a folder head of a page is a name: its rows are this page\'s, not the folder\'s');
  assert.doesNotMatch(open.textContent, /:\d+|line \d/i);
  assert.equal(open.querySelectorAll('button.fx-row').length, 0);
  // A binding on a dead or stale file says so in words; the others say nothing.
  const stale = served.filter((path) => page.srv.nodes.get(UX).pages['down/implements'].find((row) => row.path === path).condition === 'stale');
  assert.deepEqual(stale, ['mobile/app/outbound/index.tsx']);
  assert.deepEqual(files.filter((li) => li.querySelector('.pill')).map((li) => [li.getAttribute('title'), li.querySelector('.pill').textContent]), [[stale[0], S.focus.group.condition.stale]]);
  assert.equal(S.focus.group.condition.stale, 'stale file');
  page.done();
});

test('the head of a code group says the files of the answer, each once, and what opens the group says its bindings', async (t) => {
  const group = WHOLE.result.down.find((entry) => entry.key === 'implements');
  assert.deepEqual([group.files, group.total], [8, 9], 'the sample has a file that is bound twice');
  const page = mount(t);
  await page.open(node(UX));
  assert.equal(page.group('down', 'implements').querySelector('.fx-gtypes').textContent, S.focus.group.files(group.files));
  assert.deepEqual(texts(page.act('more', page.group('down', 'implements'))), [S.focus.group.fileRows(group.total)], 'a row of the opened group is a binding');
  page.done();
});

test('a file row of an opened code group says which part of the Node its binding points at, as the text the server sent; a binding of the whole Node says nothing more', async (t) => {
  // The contract's sample: four bindings of one file and one unit, of the whole Node and of three parts of it.
  const parts = sample('group', 'the bindings of a file bound to two parts of the Node').result;
  assert.deepEqual([parts.id, new Set(parts.files.map((row) => `${row.path} ${row.unit}`)).size], [API, 1]);
  const nodes = model();
  nodes.set(API, entryOf({ target: nodes.get(API).answer.result.target, down: { [parts.group]: structuredClone(parts.files) }, expects: { implements: true, verifies: false } }));
  const page = mount(t, { nodes });
  await page.open(node(API));
  const closed = page.group('down', parts.group);
  assert.deepEqual([closed.querySelector('.fx-gtypes').textContent, texts(page.act('more', closed))], [S.focus.group.files(1), [S.focus.group.fileRows(4)]], 'one file, four bindings');
  assert.equal(closed.querySelectorAll('.fx-nodepath').length, 0, 'a folder row of the closed group is no binding and names no part');
  await page.press(page.act('more', closed)[0]);
  const rows = [...page.group('down', parts.group).querySelectorAll('.fx-file')];
  const shown = rows.map((li) => (li.querySelector('.fx-nodepath') ? li.querySelector('.fx-nodepath').textContent : null));
  assert.deepEqual(shown, parts.files.map((row) => row.nodePath), 'each row shows its own, exactly as it came');
  assert.deepEqual(shown.slice(0, 3), [null, '/content/endpoints/0', '/content/endpoints/1']);
  assert.ok(shown[3].startsWith(CONTRACT.values.ellipsis) && [...shown[3]].length === CONTRACT.values.nodePathChars, 'one the server cut is shown as cut: the page shortens nothing itself');
  assert.deepEqual(rows.map((li) => li.querySelector('.fx-unit').textContent), Array(4).fill('postOrder'));
  assert.equal(new Set(rows.map((li) => li.textContent)).size, 4, 'no two rows read the same any more');
  // The row of the whole Node has nothing extra: no element, no word for a screen reader.
  assert.deepEqual([rows[0].querySelectorAll('.fx-nodepath').length, rows[0].textContent.includes(S.focus.group.nodePath)], [0, false]);
  // What the pointer is, for a pointer that hovers and for a screen reader, in both languages.
  const part = rows[1].querySelector('.fx-nodepath');
  assert.equal(part.getAttribute('title'), S.focus.group.nodePathTitle);
  assert.ok(rows[1].textContent.includes(`${S.focus.group.nodePath} /content/endpoints/0`));
  for (const table of [EN, KO]) assert.ok(table.focus.group.nodePath && table.focus.group.nodePathTitle);
  // Another group, of nine bindings: the rows that name a part show it, the bindings of the whole Node show none.
  await page.open(node(UX));
  await page.press(page.act('more', page.group('down', 'implements'))[0]);
  const served = page.srv.nodes.get(UX).pages['down/implements'];
  const files = [...page.group('down', 'implements').querySelectorAll('.fx-file')];
  const partOf = (li) => (li.querySelector('.fx-nodepath') ? li.querySelector('.fx-nodepath').textContent : null);
  const byFile = (pairs) => pairs.map(([path, part]) => `${path} ${part}`).sort(); // the screen puts the rows under their folders
  assert.deepEqual(byFile(files.map((li) => [li.getAttribute('title'), partOf(li)])), byFile(served.map((row) => [row.path, row.nodePath])));
  assert.deepEqual([served.filter((row) => row.nodePath !== null).map((row) => row.nodePath), served.length], [['/content/steps/2'], 9]);
  page.done();
});

test('the row and the head that gather what got no row of its own say that they are the rest of their folder', async (t) => {
  assert.notEqual(S.focus.group.restOf('src/implements'), 'src/implements');
  const pathOf = (li) => li.querySelector('.fx-path').textContent;
  const page = mount(t);
  await page.open(node(FULL_ID));
  // A closed group: the server's folder rows. The rest row holds a part of the folder it names, so its count is not the folder's.
  const { folders, files } = page.srv.nodes.get(FULL_ID).answer.result.down.find((group) => group.key === 'implements');
  const at = folders.findIndex((row) => row.rest);
  assert.ok(at >= 0 && folders[at].files < files, 'the answer has a rest row');
  const closed = rowsOf(page.group('down', 'implements'));
  assert.equal(pathOf(closed[at]), S.focus.group.restOf(folders[at].path));
  assert.equal(closed[at].querySelector('.fx-type').textContent, S.focus.group.files(folders[at].files));
  for (const [index, row] of folders.entries()) if (!row.rest) assert.equal(pathOf(closed[index]), row.path, 'a folder with a row of its own is named by its path alone');
  // The opened group: the folder heads groups.mjs makes of the page.
  await page.press(page.act('more', page.group('down', 'implements'))[0]);
  const heads = [...page.group('down', 'implements').querySelectorAll('.fx-fhead')].map(pathOf);
  assert.equal(heads.length, 6);
  assert.deepEqual(heads.filter((head) => !head.startsWith('src/implements/')), [S.focus.group.restOf('src/implements')], heads.join(' | '));
  // The contract's sample of a cut answer has such a row too.
  await page.open(node(CUT.result.target.id));
  const cut = CUT.result.down.find((group) => group.key === 'implements').folders;
  const rest = cut.findIndex((row) => row.rest);
  assert.ok(rest >= 0);
  assert.equal(pathOf(rowsOf(page.group('down', 'implements'))[rest]), S.focus.group.restOf(cut[rest].path));
  page.done();
});

test('a group\'s line is solid when a connection is confirmed and dotted when all are suggested; status is a symbol and a word, never a colour', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  const lines = Object.fromEntries(page.all('.fx-group').map((el) => [`${el.dataset.side}/${el.dataset.key}`, el.querySelector('.fx-line').className]));
  assert.deepEqual(lines, { 'up/L1': 'fx-line solid', 'up/L2': 'fx-line solid', 'up/related_to': 'fx-line dotted plain', 'down/L4': 'fx-line solid', 'down/L6': 'fx-line dotted',
    'down/implements': 'fx-line solid', 'down/verifies': 'fx-line dotted' }, 'the server\'s `line` of each group; related_to has no direction');
  for (const group of page.all('.fx-group')) {
    assert.equal(group.querySelectorAll('.fx-line').length, 1);
    assert.equal(group.querySelector('.fx-line').getAttribute('aria-hidden'), 'true');
    const dotted = group.querySelector('.fx-line').classList.contains('dotted');
    assert.ok(group.querySelector('.fx-ghead').textContent.includes(dotted ? S.focus.group.dotted : S.focus.group.solid), 'the head says the line in words');
  }
  const rows = rowsOf(page.group('up', 'L1'));
  assert.deepEqual(rows.map((li) => li.querySelector('.fx-st').textContent), ['●', '◌']);
  assert.deepEqual(rows.map((li) => li.querySelector('.sr-only').textContent.trim()), [S.edgeStatus.confirmed, S.edgeStatus.suggested]);
  // Colour is the layer alone: an element of the screen is styled by the layer's token or not at all.
  for (const el of page.all('*')) {
    for (const [name, value] of Object.entries(el.style.props)) assert.match(`${name}: ${value}`, /^(--lc|--c|--ct|background): var\(--(layer-[0-6](-text)?|fg-[23])\)$/, el.className);
    assert.doesNotMatch(el.className, /\b(ok|warn|err|confirmed|suggested)\b/, 'no class a status colour could hang on');
  }
  const source = readFileSync(new URL('../focus.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /--status|status-(ok|warn|err)/, 'focus.mjs names no status colour');
  const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  const block = css.slice(css.indexOf('/* Connections (first tab, focus.mjs)'));
  assert.ok(block.length > 2000 && block.length < css.length, 'the Connections rules are the last block of app.css');
  assert.doesNotMatch(block.replace(/\/\*[\s\S]*?\*\//g, ''), /--status|animation|transition|@keyframes/, 'its rules use no status colour and nothing moves');
  assert.match(block, /\.fx-line\.dotted \{ border-top-style: dotted; \}/);
  page.done();
});

// Nothing on the Connections tab moves (docs/gui.md, "애니메이션 0"), read from the sources, as the rules above
// are: the modules its screens are drawn with (focus.mjs with every lens screen, find.mjs, groups.mjs and
// what they import) call no motion API and name no class that app.css animates or transitions. A class
// set counts when every class of one moving selector is a word of the module's strings. The copy toast is
// app chrome (app.mjs draws it; these modules call a function they are given), so it is outside this scan.
const MOTION_API = /requestAnimationFrame|setInterval|\.animate\(|['"`]smooth['"`]|scroll-behavior/;
const STRING_LITERAL = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
// The class sets of the rules of app.css that move: an animation or a transition that is not `none`.
function movingClasses(css) {
  const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  return rules.filter(([, , body]) => /(?:^|[;\s])(?:animation|transition)(?:-[a-z-]+)?\s*:(?!\s*none\b)/.test(body))
    .flatMap(([, selectors]) => selectors.split(','))
    .map((selector) => [...selector.replace(/:not\([^)]*\)/g, '').matchAll(/\.([A-Za-z][\w-]*)/g)].map((m) => m[1]))
    .filter((classes) => classes.length);
}
// The modules `names` import, with them, by file name.
function drawnWith(names) {
  const found = new Map();
  const todo = [...names];
  while (todo.length) {
    const name = todo.pop();
    if (found.has(name)) continue;
    const source = readFileSync(new URL(`../${name}`, import.meta.url), 'utf8');
    found.set(name, source);
    for (const [, next] of source.matchAll(/from '\.\/([\w.-]+\.mjs)'/g)) todo.push(next);
  }
  return found;
}

test('nothing on the Connections tab moves: its modules call no motion API and draw no class app.css animates', () => {
  const moving = movingClasses(readFileSync(new URL('../app.css', import.meta.url), 'utf8'));
  for (const classes of [['spinner'], ['toast'], ['hstage', 'pulse'], ['sarrow']]) assert.ok(moving.some((set) => set.join('.') === classes.join('.')), `the scan reads .${classes.join('.')}`);
  const modules = drawnWith(['focus.mjs', 'find.mjs', 'groups.mjs']);
  for (const name of ['focus.mjs', 'find.mjs', 'groups.mjs', 'dom.mjs', 'detail.mjs']) assert.ok(modules.has(name), name);
  for (const [name, source] of modules) {
    assert.doesNotMatch(source, MOTION_API, `${name} calls a motion API`);
    if (name.startsWith('strings.')) continue; // words shown to people, not class names
    const words = new Set([...source.matchAll(STRING_LITERAL)].flatMap(([literal]) => literal.match(/[A-Za-z][\w-]*/g) || []));
    assert.ok(words.size > 0, name);
    for (const classes of moving) assert.ok(!classes.every((word) => words.has(word)), `${name} draws .${classes.join('.')}, which app.css moves`);
  }
});

test('Review › stands on the groups that have suggested Edges between Nodes and opens the address the server gave', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  const withEntry = page.all('.fx-group').filter((el) => page.act('review', el).length).map((el) => `${el.dataset.side}/${el.dataset.key}`);
  assert.deepEqual(withEntry, ['up/L1', 'up/related_to', 'down/L4', 'down/L6'], 'not on a group whose Edges are all confirmed (up/L2), and not on a code group');
  for (const button of page.act('review')) {
    assert.equal(button.textContent, S.focus.group.review);
    assert.doesNotMatch(button.textContent + button.getAttribute('title') + button.getAttribute('aria-label'), /\d/, 'it promises no number of rows: the queue leaves out what is deferred or in a batch');
  }
  await page.press(page.act('review', page.group('down', 'L4'))[0]);
  assert.deepEqual(page.calls.review, [WHOLE.result.review.address]);
  assert.equal(WHOLE.result.review.address, CONTRACT.values.addresses.review.replace('{id}', UX));
  // A code group with suggested bindings only has none either.
  await page.open(node(SUGGESTED.result.target.id));
  assert.deepEqual(page.all('.fx-group').filter((el) => page.act('review', el).length).map((el) => el.dataset.key), ['L3']);
  page.done();
});

test('a press on a Node row walks there: the address names the Node, one history entry is added, and the path grows by the relation and its direction', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  assert.deepEqual(page.nav.hashes(), ['', node(UX)]);
  // Down: API-001 depends on UX-011.
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.nav.read(), node(API));
  assert.deepEqual(page.nav.hashes(), ['', node(UX), node(API)], 'one entry a walk');
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  assert.equal(page.title().textContent, '출고 지시 API');
  assert.deepEqual(page.calls.targets, [API], 'the page is told, so that its list and its details follow');
  assert.deepEqual(page.srv.paths().slice(-1), [`/api/focus/node/${API}`], 'a walk asks for the one Node and nothing else');
  // Up: API-001 rests on UX-011, a step further, not a step back.
  await page.press(page.act('row', page.group('up', 'L3'))[0]);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011`);
  // A related_to row has no direction.
  await page.press(page.act('row', page.group('up', 'related_to'))[0]);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011 ↔related_to GLO-001`);
  assert.equal(page.nav.read(), node('n_glo_wave'));
  assert.deepEqual(page.nav.state().focus.trail.map((step) => step.id), [UX, API, UX, 'n_glo_wave'], 'the entry keeps the path');
  assert.ok(page.bar.querySelector('.fx-crumbs').textContent.includes(S.focus.via.down('depends_on')), 'the relation in words too');
  assert.equal(page.bar.querySelector('.fx-crumbs li[aria-current=location] .fx-step').textContent, 'GLO-001');
  // The browser's Back brings the path of that moment back, and adds nothing.
  await page.back();
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011`);
  assert.equal(page.nav.entries.length, 5);
  await page.back(1);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011 ↔related_to GLO-001`);
  page.done();
});

test('a Node opened from anywhere else starts a new path; an address typed does too', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.screen.trail.length, 2);
  // The search box, a row of a list, another tab, a link of the details.
  page.screen.start({ id: UX, key: 'UX-011', title: '출고 지시 화면', layer: 'L3' });
  await settled();
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  assert.deepEqual(page.nav.hashes(), ['', node(UX), node(API), node(UX)]);
  assert.deepEqual(page.calls.targets, [API], 'the page opened it: it is not told what it did itself');
  // An address typed over the walked one (no path in its entry).
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  await page.open(node('n_api_stock'));
  assert.equal(page.path(), `${S.focus.home} API-004`);
  // The same Node opened again from elsewhere after a walk to it: the path starts over there too.
  await page.press(page.act('row', page.group('up', 'L3'))[0]);
  assert.equal(page.screen.trail.length, 2);
  page.screen.start({ id: UX });
  await settled();
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  page.done();
});

test('a walk from a row of an opened group names the relation by the side of that group, as a row of a closed one does', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('more', page.group('down', 'L4'))[0]);
  assert.equal(rowsOf(page.group('down', 'L4')).length, 7, 'the rows on screen are the page of the group route');
  await page.press(page.act('row', page.group('down', 'L4'))[0]); // API-001 depends on UX-011
  assert.equal(page.nav.read(), node(API));
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  assert.deepEqual(page.nav.state().focus.trail.map((step) => step.via), [null, { type: 'depends_on', dir: 'down' }]);
  // The other side, by a row that only the page has (the model has no such Node: the path names the step all the same).
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('up', 'L5'))[0]);
  await page.press(page.act('row', page.group('up', 'L5'))[7]);
  assert.equal(page.path(), `${S.focus.home} FULL-001 depends_on→ U5-007`);
  page.done();
});

test('the Node that is open, opened again by the same path, adds no history entry; by another path it adds one', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  const entries = page.nav.entries.length;
  page.screen.start({ id: UX, key: 'UX-011', title: WHOLE.result.target.title, layer: 'L3' }); // the same row of the list pressed again, the same pick of the search box
  await settled();
  page.screen.start({ id: UX });
  await settled();
  assert.equal(page.nav.entries.length, entries, 'one press of Back still leaves the Node');
  // Walked to, the same Node from the list starts a new path: that is another entry at the same address.
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  await page.press(page.act('row', page.group('up', 'L3'))[0]);
  assert.equal(page.nav.entries.length, entries + 2);
  page.screen.start({ id: UX });
  await settled();
  assert.deepEqual(page.nav.hashes().slice(entries), [node(API), node(UX), node(UX)]);
  // The tab's start, asked for again while it is the address: nothing either.
  await page.press(page.act('home', page.bar)[0]);
  const atStart = page.nav.entries.length;
  page.screen.leave();
  assert.equal(page.nav.entries.length, atStart);
  page.done();
});

test('Back and Forward between two entries of one Node bring the path of each, and ask nothing', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  await page.press(page.act('row', page.group('up', 'L3'))[0]);
  const walked = `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011`;
  assert.equal(page.path(), walked);
  page.screen.start({ id: UX }); // the same Node from the list: a new path, a new entry at the same address
  await settled();
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  const asked = page.srv.asked.length;
  await page.back(); // the entry before: the same Node, at the end of the walk
  assert.equal(page.nav.read(), node(UX));
  assert.equal(page.path(), walked, 'the path of the entry reached, not of the entry left');
  assert.deepEqual(page.screen.trail.map((step) => step.id), page.nav.state().focus.trail.map((step) => step.id));
  await page.back(1);
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  assert.equal(page.srv.asked.length, asked, 'the Node is on screen already: it is not read again');
  // Alt+← is then one step back on the path that came with the entry.
  await page.back();
  assert.equal(page.screen.keys(key({ altKey: true, target: page.title() })), true);
  await settled();
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  page.done();
});

test('a step of the path goes back to it, and Alt+← goes back exactly one step, each as one new history entry', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  await page.press(page.act('row', page.group('up', 'L3'))[0]);
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011 ←depends_on API-001`);
  const entries = page.nav.entries.length;
  // Alt+←: one step, whatever the history holds.
  const pressed = key({ altKey: true, target: page.title() });
  assert.equal(page.screen.keys(pressed), true);
  await settled();
  assert.ok(pressed.defaultPrevented, 'the browser does not go back in its history as well');
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001 depends_on→ UX-011`);
  assert.equal(page.nav.entries.length, entries + 1);
  assert.equal(page.nav.read(), node(UX));
  assert.deepEqual(page.calls.targets.slice(-1), [UX]);
  // A key that is held goes no further.
  const held = key({ altKey: true, repeat: true, target: page.title() });
  assert.equal(page.screen.keys(held), true);
  assert.ok(held.defaultPrevented);
  assert.equal(page.screen.trail.length, 3);
  // A step of the path: back to that step, the ones after it go.
  const steps = page.act('step', page.bar);
  assert.deepEqual(texts(steps), ['UX-011', 'API-001'], 'every step but the last is a control');
  await page.press(steps[0]);
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  assert.equal(page.nav.entries.length, entries + 2);
  // Nothing to go back to: the key is the browser's.
  const alone = key({ altKey: true, target: page.title() });
  assert.equal(page.screen.keys(alone), false);
  assert.ok(!alone.defaultPrevented);
  // In a text field, on another tab, or with another modifier the key is not this screen's.
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  for (const fields of [{ target: { tagName: 'INPUT' } }, { target: { tagName: 'TEXTAREA' } }, { target: { tagName: 'DIV', isContentEditable: true } }, { ctrlKey: true }, { defaultPrevented: true }]) {
    const other = key({ altKey: true, target: page.title(), ...fields });
    assert.equal(page.screen.keys(other), false, JSON.stringify(Object.keys(fields)));
  }
  page.calls.open = false;
  assert.equal(page.screen.keys(key({ altKey: true, target: page.title() })), false, 'another tab is open');
  assert.equal(page.screen.trail.length, 2);
  page.calls.open = true;
  // The browser's Back after an Alt+← undoes it: the path of the entry before.
  assert.equal(page.screen.keys(key({ altKey: true, target: page.title() })), true);
  await settled();
  assert.equal(page.path(), `${S.focus.home} UX-011`);
  await page.back();
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  page.done();
});

test('a long path keeps 20 steps and shows the last 5; the older ones unfold from one button', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  for (let step = 0; step < 6; step += 1) await page.press(page.act('row', page.group(step % 2 ? 'up' : 'down', step % 2 ? 'L3' : 'L4'))[0]);
  assert.equal(page.screen.trail.length, 7);
  const fold = page.act('fold', page.bar)[0];
  assert.equal(fold.textContent, S.focus.folded(2));
  assert.equal(page.bar.querySelectorAll('.fx-step').length, 5);
  await page.press(fold);
  assert.equal(page.bar.querySelectorAll('.fx-step').length, 7);
  assert.equal(page.act('fold', page.bar).length, 0);
  same(page.dom.document.activeElement, page.act('step', page.bar)[0], 'the keyboard goes to the first of the steps that came out');
  for (let step = 6; step < 24; step += 1) await page.press(page.act('row', page.group(step % 2 ? 'up' : 'down', step % 2 ? 'L3' : 'L4'))[0]);
  assert.equal(page.screen.trail.length, 20);
  assert.equal(page.nav.state().focus.trail.length, 20);
  await page.press(page.act('fold', page.bar)[0]);
  assert.equal(page.bar.querySelector('.fx-cutoff .sr-only').textContent, S.focus.trailCut, 'the path says that its start is no longer kept');
  page.done();
});

test('the tab without a Node shows the search and the 8 Nodes opened last, and asks the server nothing', async (t) => {
  const page = mount(t);
  await page.open('#focus');
  assert.equal(page.title().textContent, S.focus.start);
  assert.equal(page.srv.asked.length, 0);
  const recent = page.act('recent');
  assert.equal(recent.length, 8, 'the search box keeps 8; were it to hand more, 8 are shown');
  assert.equal(recent[1].textContent, 'REC-001Recent 1L4');
  await page.press(page.act('search')[0]);
  assert.equal(page.calls.search, 1);
  assert.equal(page.path(), S.focus.home);
  assert.equal(page.act('home', page.bar).length, 0, 'the start is where the viewer is: no link to it');
  assert.deepEqual([...page.bar.querySelectorAll('.fx-trail button')], [], 'and the path of the start holds no control at all: no link to a map');
  // A Node of the list opens with a new path, as one entry.
  await page.press(recent[0]);
  assert.equal(page.nav.read(), node(API));
  assert.equal(page.path(), `${S.focus.home} API-001`);
  assert.deepEqual(page.calls.targets, [API]);
  // The start again, by the first item of the path.
  await page.press(page.act('home', page.bar)[0]);
  assert.equal(page.nav.read(), '#focus');
  assert.equal(page.title().textContent, S.focus.start);
  assert.deepEqual(page.calls.targets, [API, null]);
  same(page.dom.document.activeElement, page.title());
  page.calls.recent = [];
  page.screen.show();
  assert.equal(page.act('recent').length, 0);
  assert.ok(page.root.textContent.includes(S.focus.noRecent));
  // An address of a kind the screen does not show, and an id that is none: said, and nothing is asked.
  const asked = page.srv.asked.length;
  for (const hash of ['#focus/page/a_page', '#focus/file/a%20b', '#focus/node/a%20b', '#focus/node/x', '#focus/doc/f_0123.4/x', '#focus/batch/b.one', '#focus/change/c']) {
    await page.open(hash);
    assert.equal(page.title().textContent, S.focus.unshowable, hash);
    assert.equal(page.root.querySelector('.fx-start .fx-lead').textContent, S.focus.unshowableLead, hash);
    assert.equal(page.srv.asked.length, asked, hash);
  }
  // The lead names what the tab shows since P4: a Node through its lenses, a rule's scope, a file, a document, an input batch and a ChangeSet.
  assert.equal(EN.focus.unshowableLead, 'It shows a Node through its lenses, the scope of a rule, a file, a document of the ledger\'s index, an input batch and a ChangeSet. Search for one, or open one of the Nodes opened last.');
  assert.equal(KO.focus.unshowableLead, '연결 탭은 Node를 렌즈로 보이고, 규칙의 범위, 파일, 원장 색인의 문서, 묶음, ChangeSet도 보입니다. 검색으로 찾거나 최근에 연 Node를 여세요.');
  assert.equal(page.act('home', page.bar).length, 1);
  page.done();
});

test('a Node the model does not have is said so, with the search and the Nodes opened last', async (t) => {
  const page = mount(t);
  await page.open(node('n_nobody_here'));
  assert.equal(page.title().textContent, S.focus.unknown);
  assert.ok(page.root.textContent.includes('n_nobody_here'));
  assert.equal(page.all('.fx-group').length + page.all('.fx-verdict').length, 0);
  assert.equal(page.act('search').length, 1);
  assert.equal(page.act('recent').length, 8);
  assert.equal(page.act('retry').length, 0, 'asking again would say the same');
  assert.deepEqual(page.calls.failures, [], 'it is no failure of the server');
  assert.equal(page.live(), S.focus.unknown);
  await page.press(page.act('recent')[0]);
  assert.equal(page.title().textContent, '출고 지시 API');
  assert.equal(page.path(), `${S.focus.home} API-001`);
  page.done();
});

test('a read that fails shows the error and [Try again]; the retry reads the same Node with its path', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  page.srv.errors.set(API, { code: 'STORE_BUSY', message: 'project is locked by another Inspan process; retry', status: 423 });
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  const box = page.root.querySelector('.error');
  assert.equal(box.dataset.code, 'STORE_BUSY');
  assert.equal(page.title().textContent, 'API-001 출고 지시 API', 'the screen still says which Node it could not read');
  assert.equal(page.all('.fx-group').length + page.all('.fx-verdict').length, 0, 'and shows no number of the Node before');
  assert.deepEqual(page.calls.failures, ['STORE_BUSY']);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  page.srv.errors.clear();
  await page.press(page.act('retry')[0]);
  assert.equal(page.title().textContent, '출고 지시 API');
  same(page.root.querySelector('.error'), null);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  same(page.dom.document.activeElement, page.title(), '[Try again] went with its error box: the keyboard is on the heading');
  // A failed read is read again when the tab is shown again (the page reads failed panes when the status is back).
  page.srv.errors.set(UX, { code: 'NETWORK', message: 'no connection' });
  page.screen.start({ id: UX });
  await settled();
  assert.equal(page.root.querySelector('.error').dataset.code, 'NETWORK');
  page.srv.errors.clear();
  page.screen.show();
  await settled();
  assert.equal(page.title().textContent, WHOLE.result.target.title);
  // A page of a group that fails: the error stands in the group, the rows on screen stay, and the retry asks for that page.
  page.srv.errors.set(`${UX}/group`, { code: 'INTERNAL_ERROR', message: 'boom', status: 500 });
  await page.press(page.act('more', page.group('down', 'L4'))[0]);
  const l4 = page.group('down', 'L4');
  assert.equal(l4.querySelector('.error').dataset.code, 'INTERNAL_ERROR');
  assert.equal(rowsOf(l4).length, 6);
  assert.deepEqual(page.calls.failures, ['STORE_BUSY', 'NETWORK', 'INTERNAL_ERROR']);
  same(page.dom.document.activeElement, page.act('retry', l4)[0]);
  page.srv.errors.clear();
  await page.press(page.act('retry', l4)[0]);
  assert.equal(rowsOf(page.group('down', 'L4')).length, 7);
  same(page.group('down', 'L4').querySelector('.error'), null);
  page.done();
});

test('while a Node is read the card shows who it is and no number of the Node before', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  page.srv.hold();
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.equal(page.root.querySelector('.fx-body').getAttribute('aria-busy'), 'true');
  assert.equal(page.title().textContent, '출고 지시 API', 'the row said its key, title and layer');
  assert.ok(page.root.textContent.includes(S.focus.reading));
  assert.equal(page.all('.fx-group').length + page.all('.fx-verdict').length + page.all('.fx-n').length + page.all('.fx-mark').length, 0);
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`, 'the path and the address are the new Node\'s at once');
  assert.equal(page.live(), S.focus.readingOf('API-001 출고 지시 API'));
  await page.srv.free();
  assert.equal(page.root.querySelector('.fx-body').getAttribute('aria-busy'), 'false');
  assert.equal(page.all('.fx-verdict').length, 1);
  assert.equal(page.live(), S.focus.opened('API-001 출고 지시 API', 1, 1), 'a screen reader hears what opened');
  // An address knows the id alone: the id stands until the answer names the Node.
  page.srv.hold();
  await page.open(node('n_api_stock'));
  assert.equal(page.title().textContent, 'n_api_stock');
  await page.srv.free();
  assert.equal(page.title().textContent, SUGGESTED.result.target.title);
  assert.equal(page.path(), `${S.focus.home} API-004`);
  page.done();
});

test('an answer that comes late is dropped: of a Node walked away from, and of a group left', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  page.srv.hold();
  // Two walks before either answer: the first answer comes last.
  page.screen.start({ id: API });
  page.screen.start({ id: 'n_api_stock' });
  await settled();
  assert.deepEqual(page.srv.waiting.map((request) => request.path), [`/api/focus/node/${API}`, '/api/focus/node/n_api_stock']);
  await page.srv.release(1);
  assert.equal(page.title().textContent, SUGGESTED.result.target.title);
  await page.srv.release(0);
  assert.equal(page.title().textContent, SUGGESTED.result.target.title, 'the answer of the Node left behind draws nothing');
  assert.equal(page.path(), `${S.focus.home} API-004`);
  assert.equal(page.nav.read(), node('n_api_stock'));
  // A failure that comes late is dropped as well: no error box, and the page is not told of one.
  page.srv.hold();
  page.srv.errors.set(UX, { code: 'INTERNAL_ERROR', message: 'boom', status: 500 });
  page.screen.start({ id: UX });
  page.screen.start({ id: 'n_api_stock' });
  await settled();
  await page.srv.release(1);
  await page.srv.release(0);
  assert.equal(page.title().textContent, SUGGESTED.result.target.title);
  same(page.root.querySelector('.error'), null, 'the failure of the Node left behind draws nothing');
  assert.deepEqual(page.calls.failures, []);
  page.srv.errors.clear();
  await page.srv.free();
  // The same for the tab's start: an answer on its way does not bring a Node back.
  page.screen.start({ id: UX });
  await page.press(page.act('home', page.bar)[0]);
  await page.srv.free();
  assert.equal(page.title().textContent, S.focus.start);
  // A group: its page comes after another group was opened, and after the Node was left.
  await page.open(node(FULL_ID));
  page.srv.hold();
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  await page.press(page.act('more', page.group('up', 'L5'))[0]);
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(1);
  assert.deepEqual(page.all('.fx-group.open').map((el) => el.dataset.key), ['L5']);
  assert.equal(rowsOf(page.group('up', 'L5')).length, 9);
  await page.srv.release(0);
  assert.deepEqual(page.all('.fx-group.open').map((el) => el.dataset.key), ['L5'], 'the page of the group left behind opens nothing');
  assert.equal(rowsOf(page.group('down', 'L2')).length, 6);
  // A page that fails after its group was left for another: no error box in the group that is open now, and the page is not told.
  await page.press(page.act('close', page.group('up', 'L5'))[0]);
  page.srv.hold();
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  await page.press(page.act('more', page.group('up', 'L5'))[0]);
  await page.srv.release(1);
  page.srv.errors.set(`${FULL_ID}/group`, { code: 'INTERNAL_ERROR', message: 'boom', status: 500 });
  await page.srv.release(0);
  same(page.root.querySelector('.error'), null, 'the failure of the group left behind draws nothing');
  assert.deepEqual(page.all('.fx-group.open').map((el) => el.dataset.key), ['L5']);
  assert.equal(rowsOf(page.group('up', 'L5')).length, 9);
  assert.deepEqual(page.calls.failures, []);
  page.srv.errors.clear();
  await page.srv.free();
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  page.screen.start({ id: UX });
  await page.srv.free();
  assert.equal(page.title().textContent, WHOLE.result.target.title);
  assert.deepEqual(page.all('.fx-group.open'), [], 'a page of another Node\'s group is not drawn into this one');
  // A page turned twice: the first answer does not replace the second.
  await page.open(node(CUT.result.target.id));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  page.srv.hold();
  page.screen.expand('down', 'L2', 50);
  page.screen.expand('down', 'L2', 0);
  await settled();
  await page.srv.release(1);
  await page.srv.release(0);
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 50, 60));
  await page.srv.free();
  page.done();
});

test('an answer that comes when another tab\'s address is in the bar leaves that address and its history entry alone', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  page.srv.hold();
  await page.press(page.act('row', page.group('down', 'L4'))[0]); // a walk to API-001: its read is on its way
  page.nav.push('#review', null); // the person pressed the Review tab: the page writes that tab's address
  page.calls.open = false;
  await page.srv.free(); // the answer of API-001 comes now
  assert.equal(page.nav.read(), '#review', 'the address in the bar is still the other tab\'s');
  assert.equal(page.nav.state(), null, 'and its entry holds no path of this screen');
  assert.deepEqual(page.nav.hashes(), ['', node(UX), node(API), '#review']);
  // Back to this screen's own entry: the Node that was read meanwhile, with the path of the walk.
  page.calls.open = true;
  await page.back();
  assert.equal(page.title().textContent, '출고 지시 API');
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`);
  page.done();
});

test('after "model changed" the Node is read again with its path; an answer of the reading before is dropped', async (t) => {
  const page = mount(t);
  await page.open(node(UX));
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  await page.press(page.act('more', page.group('down', 'implements'))[0]);
  assert.equal(page.all('.fx-group.open').length, 1);
  const asked = page.srv.asked.length;
  page.screen.reload();
  await settled();
  assert.deepEqual(page.srv.paths().slice(asked), [`/api/focus/node/${API}`], 'the Node on screen is asked for again, and only it');
  assert.equal(page.path(), `${S.focus.home} UX-011 ←depends_on API-001`, 'the path stays');
  assert.deepEqual(page.all('.fx-group.open'), [], 'the open group folds: its rows were of the model before');
  assert.equal(page.nav.entries.length, 3, 'a reload adds no history entry');
  // The model now says something else of the Node: the screen shows that.
  const changed = entryOf({ target: { ...page.srv.nodes.get(API).answer.result.target, title: 'Renamed' }, up: { L3: nodeRows('L3', 'depends_on', 2, 0, 'UX') } });
  page.srv.nodes.set(API, changed);
  page.srv.hold();
  page.screen.reload(); // the first reading, still on its way when the model changes again
  await settled();
  page.srv.nodes.set(API, entryOf({ target: { ...changed.answer.result.target, title: 'Renamed twice' } }));
  page.screen.reload();
  await settled();
  assert.equal(page.srv.waiting.length, 2);
  await page.srv.release(1);
  assert.equal(page.title().textContent, 'Renamed twice');
  // (The stand-in answers each request from the model of the moment it is let go; the first one is let go last.)
  page.srv.nodes.set(API, changed);
  await page.srv.release(0);
  assert.equal(page.title().textContent, 'Renamed twice', 'the answer of the earlier reading draws nothing');
  await page.srv.free();
  // While another tab is open nothing is asked; the Node is read when this tab is shown again.
  page.calls.open = false;
  const before = page.srv.asked.length;
  page.screen.reload();
  await settled();
  assert.equal(page.srv.asked.length, before);
  page.calls.open = true;
  page.screen.show();
  await settled();
  assert.equal(page.srv.asked.length, before + 1);
  assert.equal(page.title().textContent, 'Renamed');
  page.screen.show();
  await settled();
  assert.equal(page.srv.asked.length, before + 1, 'and only once');
  // A read on its way when the model changes behind another tab: its answer is of the model before and
  // draws nothing; the Node is read when the tab is shown again.
  page.srv.hold();
  page.screen.start({ id: UX });
  await settled();
  page.calls.open = false;
  page.screen.reload();
  await page.srv.free();
  assert.equal(page.all('.fx-verdict').length, 0, 'the answer of the reading before the change is not drawn');
  assert.equal(page.root.querySelector('.fx-body').getAttribute('aria-busy'), 'true');
  page.calls.open = true;
  page.screen.show();
  await settled();
  assert.equal(page.title().textContent, WHOLE.result.target.title);
  assert.equal(page.srv.asked.length, before + 3);
  // The start of the tab has nothing to read.
  await page.open('#focus');
  page.screen.reload();
  await settled();
  assert.equal(page.srv.asked.length, before + 3);
  page.done();
});

test('the keyboard: after a walk it is on the new target\'s heading, an opened group gives it to its new rows, a folded one to what opens it', async (t) => {
  const page = mount(t, { bar: true });
  await page.open(node(FULL_ID));
  assert.equal(page.title().getAttribute('tabindex'), '-1');
  // Opening a group: the keyboard goes on where the rows were cut off.
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  same(page.dom.document.activeElement, page.act('row', page.group('down', 'L2'))[6], 'the first row that was not on screen before');
  // Turning a page keeps it on the button pressed, which stays a button that can hold it.
  await page.press(page.act('next', page.group('down', 'L2'))[0]);
  same(page.dom.document.activeElement, page.act('next', page.group('down', 'L2'))[0]);
  assert.equal(page.act('next', page.group('down', 'L2'))[0].disabled, false, 'it says it cannot be pressed by aria-disabled, and keeps the keyboard');
  // Folding: back to what opens the group.
  await page.press(page.act('close', page.group('down', 'L2'))[0]);
  same(page.dom.document.activeElement, page.act('more', page.group('down', 'L2'))[0]);
  // A code group has no control in its rows: the list itself takes the keyboard.
  await page.press(page.act('more', page.group('down', 'verifies'))[0]);
  same(page.dom.document.activeElement, page.group('down', 'verifies').querySelector('.fx-rows'));
  assert.equal(page.group('down', 'verifies').querySelector('.fx-rows').getAttribute('tabindex'), '-1');
  // While a page is on its way the control that asked keeps the keyboard.
  page.srv.hold();
  await page.press(page.act('more', page.group('up', 'L1'))[0]);
  same(page.dom.document.activeElement, page.act('more', page.group('up', 'L1'))[0]);
  assert.equal(page.dom.document.activeElement.getAttribute('aria-busy'), 'true');
  await page.srv.free();
  same(page.dom.document.activeElement, page.act('row', page.group('up', 'L1'))[6]);
  // A walk: the heading of the new target, while it is read and when it is here.
  page.srv.hold();
  await page.press(page.act('row', page.group('up', 'L1'))[0]);
  same(page.dom.document.activeElement, page.title());
  await page.srv.free();
  same(page.dom.document.activeElement, page.title());
  assert.equal(page.title().textContent, S.focus.unknown, 'the row led to a Node this model does not have: the keyboard is on what says so');
  // A step of the path, in its bar outside the screen: the heading again.
  await page.press(page.act('step', page.bar)[0]);
  same(page.dom.document.activeElement, page.title());
  assert.equal(page.title().textContent, 'Everything at once');
  // Alt+← from a row.
  await page.press(page.act('row', page.group('up', 'L1'))[0]);
  page.act('search')[0].focus();
  page.screen.keys(key({ altKey: true, target: page.act('search')[0] }));
  await settled();
  same(page.dom.document.activeElement, page.title());
  // A press that left the keyboard nowhere (a pointer, in a browser that does not focus a button it presses): the heading takes it.
  page.dom.document.activeElement = page.dom.document.body;
  page.act('row', page.group('down', 'L2'))[0].click();
  await settled();
  same(page.dom.document.activeElement, page.title());
  await page.press(page.act('step', page.bar)[0]);
  // A Node opened while the keyboard is elsewhere (the list, the search box) leaves it there.
  const outside = page.dom.el('input');
  page.dom.document.body.append(outside);
  outside.focus();
  page.screen.start({ id: UX });
  await settled();
  flushFocus();
  same(page.dom.document.activeElement, outside);
  // Every control of the screen is a button, or a heading or list that only takes the keyboard when it is given it.
  for (const el of [...page.all('[data-act]'), ...page.act('home', page.bar)]) {
    assert.ok(el.localName === 'button' || el.getAttribute('tabindex') === '-1', `${el.localName}[data-act=${el.dataset.act}]`);
    if (el.localName === 'button') assert.equal(el.disabled, false);
  }
  page.done();
});

test('the screen asks the two Focus routes and nothing else, and its path offers no way to a map of the whole model', async (t) => {
  const page = mount(t, { bar: true });
  await page.open(node(UX));
  assert.deepEqual(page.srv.paths(), [`/api/focus/node/${UX}`], 'the first draw of a Node: one request');
  await page.press(page.act('row', page.group('down', 'L4'))[0]);
  assert.deepEqual(page.srv.paths(), [`/api/focus/node/${UX}`, `/api/focus/node/${API}`], 'a walk: one more');
  // The bar holds the path and nothing else: the way to the start and the step walked from. The link to
  // the map that stood at its end went with the map.
  assert.deepEqual([...page.bar.querySelectorAll('button')].map((el) => el.dataset.act), ['home', 'step']);
  assert.deepEqual(page.act('map', page.bar), []);
  assert.doesNotMatch(page.bar.textContent, /map/i);
  assert.equal(page.screen.openMap, undefined, 'and the screen is handed no opener of one');
  page.done();
});

test('a whole title and path come with the group\'s own rows when the first answer was cut', async (t) => {
  const nodes = model();
  const long = (text) => `${text} ${'x'.repeat(60)}`;
  const rows = nodeRows('L2', 'depends_on', 2, 1, 'PRD').map((row) => ({ ...row, title: long(row.title) }));
  const cut = entryOf({ target: { id: 'n_cut_chars', key: 'CUT-001', title: 'Cut', layer: 'L1', type: 'process', lifecycle: 'draft' }, cut: { rows: 6, chars: 48 },
    down: { L2: rows.map((row) => ({ ...row, title: `${row.title.slice(0, 47)}…` })) } });
  cut.pages['down/L2'] = rows;
  nodes.set('n_cut_chars', cut);
  const page = mount(t, { nodes });
  await page.open(node('n_cut_chars'));
  assert.equal(page.root.querySelector('.fx-cut').textContent, [S.focus.cutChars(48), S.focus.cutWhole].join(' '));
  const group = page.group('down', 'L2');
  assert.equal(rowsOf(group).length, 3);
  assert.deepEqual(texts(page.act('more', group)), [S.focus.group.whole], 'every row is here, shortened: the group still opens');
  await page.press(page.act('more', group)[0]);
  assert.equal(page.group('down', 'L2').querySelector('.fx-title').textContent, rows[0].title);
  page.done();
});

test('the status line says what the screen shows now: the start and an address it cannot show do not keep the words of the Node before', async (t) => {
  const page = mount(t);
  await page.open(node(API));
  assert.equal(page.live(), S.focus.opened('API-001 출고 지시 API', 1, 1));
  await page.open('#focus');
  assert.equal(page.live(), S.focus.start, 'the start, by its address');
  await page.open(node(API));
  await page.press(page.act('home', page.bar)[0]);
  assert.equal(page.live(), S.focus.start, 'the start, by the path\'s first step');
  await page.open(node(API));
  await page.open('#focus/page/a_page');
  assert.equal(page.live(), S.focus.unshowable, 'an address of a kind the screen does not show');
  await page.open(node(API));
  await page.open('#focus/node/a%20b');
  assert.equal(page.live(), S.focus.unshowable, 'an id that is none');
  page.done();
});

// The model as another window or a terminal left it: FULL-001 with 55 rows in its group L2 of the right
// (40 confirmed, 15 suggested), made by the server's own rules, from a snapshot the page has not seen.
const NEWER = 'd'.repeat(64);
function changeFull(page, rows = 55) {
  const before = page.srv.nodes.get(FULL_ID);
  const side = (name) => Object.fromEntries(Object.entries(before.pages).filter(([at]) => at.startsWith(`${name}/`)).map(([at, all]) => [at.slice(name.length + 1), all]));
  const down = side('down');
  down.L2 = down.L2.slice(0, rows);
  const after = entryOf({ target: before.answer.result.target, up: side('up'), down, expects: { implements: true, verifies: true } });
  after.answer.gui.snapshotHash = NEWER;
  page.srv.nodes.set(FULL_ID, after);
}

test('a page of an open group that comes from a newer model is not drawn under the head of the older one: the Node is read again and the group opens at that page under its new head', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  const head = () => page.group('down', 'L2').querySelector('.fx-gcount').textContent;
  const older = head();
  changeFull(page);
  const asked = page.srv.asked.length;
  await page.press(page.act('next', page.group('down', 'L2'))[0]);
  assert.deepEqual(page.srv.paths().slice(asked), [`/api/focus/node/${FULL_ID}/group?side=down&group=L2&offset=50&limit=50`, `/api/focus/node/${FULL_ID}`,
    `/api/focus/node/${FULL_ID}/group?side=down&group=L2&offset=50&limit=50`], 'the page, the Node from the same model, then the page again under it');
  assert.ok(page.calls.snapshots.includes(NEWER), 'the page lights "model changed"');
  const open = page.group('down', 'L2');
  assert.notEqual(head(), older, 'the head is the newer model\'s');
  assert.equal(rowsOf(open).length, 5);
  assert.equal(open.querySelector('.fx-pager .sub').textContent, S.focus.group.range(51, 55, 55), 'the rows and the head count the same group');
  same(page.dom.document.activeElement, page.act('next', open)[0], 'the keyboard is back on the button it pressed');
  page.done();
});

test('a group that has fewer pages in the newer model opens at its last one, and a group the newer model does not have stays shut', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  changeFull(page, 20);
  await page.press(page.act('next', page.group('down', 'L2'))[0]); // the second page is none in the newer model
  assert.deepEqual(page.srv.asked.at(-1).params, { side: 'down', group: 'L2', offset: 0, limit: 50 });
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(1, 20, 20));
  changeFull(page, 0);
  page.srv.nodes.get(FULL_ID).answer.gui.snapshotHash = 'e'.repeat(64);
  page.screen.expand('down', 'L2', 0);
  await settled();
  assert.equal(page.group('down', 'L2'), undefined, 'the group is gone from the head, and nothing opens');
  assert.equal(page.screen.open, null);
  page.done();
});

test('a group the newer model was to open again is forgotten when its Node cannot be read, at the start and at an address the screen cannot show', async (t) => {
  const page = mount(t);
  const groupAsked = (from) => page.srv.paths().slice(from).filter((path) => path.includes('/group?'));
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  changeFull(page);
  page.srv.errors.set(FULL_ID, { code: 'NETWORK', message: 'no connection' });
  await page.press(page.act('next', page.group('down', 'L2'))[0]); // the page is newer: the Node is read again, and that read fails
  assert.equal(page.screen.state, 'failed');
  page.srv.errors.clear();
  let asked = page.srv.asked.length;
  page.screen.retry();
  await settled();
  assert.equal(page.screen.state, 'shown');
  assert.deepEqual(groupAsked(asked), [], 'a read after the failed one opens no group at the old page');
  assert.equal(page.screen.open, null);
  for (const away of ['#focus', '#focus/page/a_page']) { // the start (leave) and an address it cannot show (miss)
    await page.press(page.act('more', page.group('down', 'L2'))[0]);
    page.srv.nodes.get(FULL_ID).answer.gui.snapshotHash = away === '#focus' ? 'e'.repeat(64) : 'f'.repeat(64);
    page.srv.hold();
    await page.press(page.act('next', page.group('down', 'L2'))[0]);
    await page.srv.release(); // the newer page: the Node is asked again, and that read waits
    assert.ok(page.screen.reopen, away);
    await page.open(away);
    assert.equal(page.screen.reopen, null, away);
    await page.srv.free();
    asked = page.srv.asked.length;
    await page.open(node(FULL_ID));
    assert.deepEqual(groupAsked(asked), [], `${away}: the Node opened later opens no group`);
    assert.equal(page.screen.open, null, away);
  }
  page.done();
});

test('[Try again] after a page that could not be turned to asks for that page, not the one on screen', async (t) => {
  const page = mount(t);
  await page.open(node(FULL_ID));
  await page.press(page.act('more', page.group('down', 'L2'))[0]);
  page.srv.errors.set(`${FULL_ID}/group`, { code: 'NETWORK', message: 'no connection' });
  await page.press(page.act('next', page.group('down', 'L2'))[0]);
  assert.equal(page.act('retry', page.group('down', 'L2')).length, 1);
  page.srv.errors.clear();
  await page.press(page.act('retry', page.group('down', 'L2'))[0]);
  assert.deepEqual(page.srv.asked.at(-1).params, { side: 'down', group: 'L2', offset: 50, limit: 50 });
  assert.equal(rowsOf(page.group('down', 'L2')).length, 10);
  assert.equal(page.group('down', 'L2').querySelector('.fx-pager .sub').textContent, S.focus.group.range(51, 60, 60));
  page.done();
});

