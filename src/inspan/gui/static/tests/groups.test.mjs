import assert from 'node:assert/strict';
import test from 'node:test';

import { GROUPS_MAX, below, byCodePoint, folderGroups } from '../groups.mjs';
import { CONTRACT, byCodePoint as contractOrder, folderCases } from './focus-contract.mjs';

// The five fields the server's folder rows have (the contract's fixture holds exactly these).
const row = ({ path, files, confirmed, suggested, rest }) => ({ path, files, confirmed, suggested, rest });
const bind = (path, status = 'confirmed', extra = {}) => ({ path, status, ...extra });

// What must hold of any answer: at most `max` groups, every row in exactly one group and in the order
// given, counts that add up to the rows, distinct files counted once.
function check(items, max, groups = folderGroups(items, max)) {
  assert.ok(groups.length <= max, `${groups.length} groups for max ${max}`);
  const seen = groups.flatMap((group) => group.rows);
  assert.equal(seen.length, items.length, 'every row is in a group, once');
  assert.equal(new Set(seen).size, items.length, 'no row twice');
  for (const item of items) assert.ok(seen.includes(item), 'a row given is a row of some group');
  for (const group of groups) {
    const places = group.rows.map((item) => items.indexOf(item));
    assert.deepEqual(places, [...places].sort((a, b) => a - b), `the rows of ${group.path} keep the order given`);
    assert.equal(group.confirmed, group.rows.filter((item) => item.status === 'confirmed').length, `${group.path}: confirmed`);
    assert.equal(group.confirmed + group.suggested, group.rows.length, `${group.path}: confirmed + suggested = its rows`);
    assert.equal(group.files, new Set(group.rows.map((item) => item.path)).size, `${group.path}: distinct files`);
    assert.ok(group.files >= 1);
    if (!group.rest) assert.equal(group.folders, 0);
    for (const item of group.rows) assert.ok(item.path === group.path || group.path === '' || item.path.startsWith(`${group.path}/`), `${item.path} is below ${group.path}`);
  }
  assert.equal(groups.reduce((sum, group) => sum + group.confirmed + group.suggested, 0), items.length, 'the counts add up to the rows given');
  assert.equal(groups.reduce((sum, group) => sum + group.files, 0), new Set(items.map((item) => item.path)).size, 'the files add up to the distinct paths');
  return groups;
}

test('groups.mjs gives the rows of the shared fixture: the page and the server agree on what a folder group is', () => {
  const cases = folderCases();
  assert.ok(cases.length >= 20, 'the fixture of the contract file is read here as it is by tests/test_gui_focus.py');
  for (const { name, max, items, groups } of cases) {
    assert.deepEqual(check(items, max).map(row), groups, name);
  }
  assert.equal(GROUPS_MAX, CONTRACT.values.folderMax.page, 'the most groups the page makes by default is the contract\'s');
  for (const [a, b] of [['a', 'b'], ['ａ', '😀'], ['😀', 'ａ'], ['a', 'a/b'], ['', 'a'], ['x', 'x']]) {
    assert.equal(Math.sign(byCodePoint(a, b)), Math.sign(contractOrder(a, b)), `${a} against ${b}: the order of the contract`);
  }
});

test('a folder tree is cut so that there are at most 40 groups, and what does not fit goes into rest groups that say what they hold', () => {
  // 60 folders of 3 files and 30 folders of one file under src/, and 5 files beside them.
  const items = [];
  for (let folder = 0; folder < 60; folder += 1) for (let file = 0; file < 3; file += 1) items.push(bind(`src/pkg${String(folder).padStart(2, '0')}/f${file}.py`));
  for (let folder = 0; folder < 30; folder += 1) items.push(bind(`src/one${String(folder).padStart(2, '0')}/only.py`, 'suggested'));
  for (let file = 0; file < 5; file += 1) items.push(bind(`src/top${file}.py`));
  const groups = check(items, GROUPS_MAX);
  assert.equal(groups.length, 40, 'the cut is to 40, the default');
  assert.deepEqual(folderGroups(items).map(row), groups.map(row), '40 is what is used when no number is given');
  const own = groups.filter((group) => !group.rest);
  const rest = groups.filter((group) => group.rest);
  assert.equal(own.length, 39);
  assert.deepEqual(own.map((group) => group.path), Array.from({ length: 39 }, (_, at) => `src/pkg${String(at).padStart(2, '0')}`), 'the largest folders are kept, ties by path');
  assert.equal(rest.length, 1, 'one rest group for the folder that was opened');
  assert.deepEqual(row(rest[0]), { path: 'src', files: 21 * 3 + 30 + 5, confirmed: 21 * 3 + 5, suggested: 30, rest: true });
  assert.equal(rest[0].folders, 21 + 30, 'the rest group says how many folders it gathers: the ones directly below it, a folder of one file too');
  assert.equal(groups[groups.length - 1], rest[0], 'rest groups come last');
  // Fewer groups asked for: fewer given, never more; with room for all, no rest group.
  // src has 60 + 30 + 5 = 95 children; a folder of 3 files is opened only when its 3 files fit.
  for (const [max, length] of [[1, 1], [2, 2], [3, 3], [7, 7], [39, 39], [41, 41], [95, 95], [96, 95], [97, 97], [200, 199], [215, 215], [5000, 215]]) {
    const cut = check(items, max);
    assert.equal(cut.length, length, `max ${max}`);
    assert.equal(cut.some((group) => group.rest), max > 1 && max < 95, `a rest group only when the children of a folder did not all fit (max ${max})`);
  }
  assert.deepEqual(folderGroups(items, 0), []);
  assert.deepEqual(folderGroups(items, -3), []);
  assert.deepEqual(folderGroups([], 40), []);
});

test('a chain of folders with one child each is one group, named by its deepest part', () => {
  const deep = 'a/b/c/d/e/f/g/h/i/j';
  const chain = [bind(`${deep}/one.py`), bind(`${deep}/two.py`, 'suggested')];
  assert.deepEqual(check(chain, 1).map(row), [{ path: deep, files: 2, confirmed: 1, suggested: 1, rest: false }], 'ten folders, one group');
  assert.deepEqual(check(chain, 40).map((group) => group.path), [`${deep}/one.py`, `${deep}/two.py`], 'with room the files are groups of their own');
  // The chain is followed below a folder that was opened too, and down to a single file.
  const forked = [bind('app/x/y/z/a.py'), bind('app/x/y/z/b.py'), bind('app/p/q/r/s/only.py')];
  assert.deepEqual(check(forked, 2).map(row), [{ path: 'app/x/y/z', files: 2, confirmed: 2, suggested: 0, rest: false },
    { path: 'app/p/q/r/s/only.py', files: 1, confirmed: 1, suggested: 0, rest: false }]);
  assert.deepEqual(check(forked, 1).map((group) => group.path), ['app'], 'one group: the deepest folder that holds everything');
});

test('odd paths: no folder, one file bound twice, 1,000 files in one folder, paths that differ only in case', () => {
  assert.deepEqual(check([bind('README.md')], 40).map(row), [{ path: 'README.md', files: 1, confirmed: 1, suggested: 0, rest: false }]);
  assert.deepEqual(check([bind('README.md'), bind('LICENSE', 'suggested')], 1).map(row), [{ path: '', files: 2, confirmed: 1, suggested: 1, rest: false }],
    'files without a folder are in the application folder, whose path is empty');
  const twice = check([bind('src/a.py', 'confirmed', { unit: 'one' }), bind('src/a.py', 'suggested', { unit: 'two' })], 40);
  assert.deepEqual(twice.map(row), [{ path: 'src/a.py', files: 1, confirmed: 1, suggested: 1, rest: false }], 'a file bound twice is one file and two rows');
  assert.deepEqual(twice[0].rows.map((item) => item.unit), ['one', 'two'], 'and the group holds both rows, with whatever else they carry');

  const many = Array.from({ length: 1000 }, (_, at) => bind(`lib/f${String(at).padStart(4, '0')}.py`, at % 4 ? 'confirmed' : 'suggested'));
  const started = performance.now();
  const flat = check(many, 40);
  assert.deepEqual(flat.map(row), [{ path: 'lib', files: 1000, confirmed: 750, suggested: 250, rest: false }], 'no child holds 2 files: the folder stays whole');
  assert.ok(performance.now() - started < 2000, 'and it does not take long');
  assert.equal(check(many, 1000).length, 1000, 'when they all fit each file is a group');
  assert.equal(check([...many, bind('bin/run.sh')], 40).length, 2);

  const cased = [bind('Src/App.py'), bind('src/App.py'), bind('src/app.py'), bind('SRC/app.py', 'suggested')];
  const byCase = check(cased, 40);
  assert.deepEqual(byCase.map((group) => group.path), ['SRC/app.py', 'Src/App.py', 'src/App.py', 'src/app.py'], 'paths that differ only in case are different files of different folders');
  const cut = check(cased, 2);
  assert.deepEqual(cut.map(row), [{ path: 'src', files: 2, confirmed: 2, suggested: 0, rest: false },
    { path: '', files: 2, confirmed: 1, suggested: 1, rest: true }]);
  assert.equal(cut[1].folders, 2, 'SRC and Src are two folders of the rest');

  // Empty parts and a backslash are names like any other: the machine's path rules play no part.
  const odd = [bind('a//b.py'), bind('/root.py'), bind('a\\b.py'), bind('')];
  assert.equal(check(odd, 40).length, 4);
  assert.deepEqual(check(odd, 1).map(row), [{ path: '', files: 4, confirmed: 4, suggested: 0, rest: false }]);
  // A status the page does not know counts as suggested, as on the server: the counts still add up.
  assert.deepEqual(check([bind('x.py', 'rejected'), bind('y.py', undefined)], 1).map(row), [{ path: '', files: 2, confirmed: 1, suggested: 1, rest: false }]);
});

test('the counts of the groups add up to the rows given, for every list and every cut', () => {
  let seed = 20261112;
  const next = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  const names = ['src', 'lib', 'app', 'test', 'Src', 'docs', 'a', 'b', 'c', '가', '😀', 'ａ'];
  for (let round = 0; round < 60; round += 1) {
    const items = Array.from({ length: 1 + next(120) }, () => {
      const depth = next(5);
      const folders = Array.from({ length: depth }, () => names[next(names.length)]);
      return bind([...folders, `f${next(9)}.py`].join('/'), next(3) ? 'confirmed' : 'suggested');
    });
    const before = JSON.stringify(items);
    for (const max of [1, 2, 3, 6, 7, 13, 40, 500]) check(items, max);
    assert.equal(JSON.stringify(items), before, 'the list given is not changed');
  }
});

test('a file is named below the folder of its group', () => {
  assert.equal(below('src/app/main.py', 'src/app'), 'main.py');
  assert.equal(below('src/app/sub/main.py', 'src/app'), 'sub/main.py');
  assert.equal(below('src/app/main.py', ''), 'src/app/main.py', 'the application folder leaves the path whole');
  assert.equal(below('src/app/main.py', 'src/app/main.py'), 'src/app/main.py', 'a group that is the file itself');
  assert.equal(below('src/application/main.py', 'src/app'), 'src/application/main.py', 'a folder whose name only starts the same is another folder');
});
