import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';

import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';
import { ERROR_POLICY, LANG, S, errorMessage, errorPolicy, pickLanguage } from '../i18n.mjs';

// Every key path with the kind of value (string, function arity, array length).
function shape(value, path = '') {
  if (typeof value === 'function') return [[path, `function/${value.length}`]];
  if (Array.isArray(value)) return [[path, `array/${value.length}`]];
  if (value && typeof value === 'object') return Object.keys(value).sort().flatMap((key) => shape(value[key], `${path}.${key}`));
  return [[path, typeof value]];
}

test('English is the default and both languages define exactly the same strings', () => {
  assert.equal(pickLanguage(null), 'en');
  assert.equal(pickLanguage('ko'), 'ko');
  assert.equal(pickLanguage('fr'), 'en');
  assert.equal(LANG, 'en', 'node has no stored preference');
  assert.equal(S, en.S);
  assert.deepEqual(shape(ko.S), shape(en.S));
  assert.deepEqual(Object.keys(ko.MESSAGES).sort(), Object.keys(en.MESSAGES).sort());
});

test('error policy rows share one shape, have a message in each language, and only busy reads retry', () => {
  for (const messages of [en.MESSAGES, ko.MESSAGES]) {
    for (const [code, row] of Object.entries(errorPolicy(messages))) {
      assert.deepEqual(Object.keys(row).sort(), ['action', 'message', 'retry'], code);
      assert.equal(typeof row.message, 'string', `${code} has a message`);
      assert.equal(row.retry, code === 'STORE_BUSY' || code === 'GUI_BUSY', code);
    }
  }
  assert.equal(errorMessage('UNKNOWN_CODE', 'fallback'), 'fallback');
  assert.equal(errorMessage('NOT_FOUND'), ERROR_POLICY.NOT_FOUND.message);
});

test('every data-s key in index.html names a string in both languages', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const keys = [...html.matchAll(/data-s="([^"]+)"/g)].map((m) => m[1]);
  const attrs = [...html.matchAll(/data-s-attr="([^"]+)"/g)].flatMap((m) => m[1].split(';').map((pair) => pair.split(':')[1]));
  assert.ok(keys.length > 10);
  for (const table of [en.S, ko.S]) {
    const lookup = (path) => path.split('.').reduce((value, key) => (value ? value[key] : undefined), table);
    for (const key of [...keys, ...attrs]) assert.equal(typeof lookup(key), 'string', key);
  }
});

test('Core state values are put into words in each language, and one Node is singular', () => {
  // ledger.py STATES and test_runs.py outcome / freshness: the screens never print the raw keys.
  const states = { pending: 0, batched: 2, reflected: 13, reference: 3, excluded: 2, deferred: 1 };
  assert.equal(ko.S.ov.bulk.docBar(states), '묶음 대기 2 · 반영 13 · 참고 3 · 제외 2 · 보류 1');
  assert.equal(en.S.ov.bulk.docBar(states), 'batched 2 · reflected 13 · reference 3 · excluded 2 · deferred 1');
  assert.equal(ko.S.ov.bulk.docBar({ pending: 4 }), '미처리 4');
  assert.equal(ko.S.ov.bulk.docBar({ later_state: 1 }), 'later_state 1', 'a state this build does not know stays visible');
  for (const outcome of ['passed', 'failed', 'no_tests']) {
    for (const freshness of ['current', 'stale']) {
      assert.doesNotMatch(ko.S.ov.runState(outcome, freshness), /[A-Za-z_]/, `${outcome} ${freshness}`);
      assert.doesNotMatch(en.S.ov.runState(outcome, freshness), /_/, `${outcome} ${freshness}`);
    }
  }
  assert.equal(ko.S.ov.runState('failed', 'stale'), '실패 · 낡음');
  assert.equal(en.S.ov.runState('passed', 'current'), 'passed · current');
  assert.equal(en.S.ov.runState('no_tests', 'stale'), 'no tests · out of date');
  assert.doesNotMatch(ko.S.ov.findings + ko.S.ov.changedMissing, /[A-Za-z]/);
  const screen = readFileSync(new URL('../overview.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(screen, /\$\{[^}]*latestTestRun\.(outcome|freshness)\}/, 'the implementation table uses S.ov.runState');
  assert.match(screen, /S\.ov\.runState\(n\.latestTestRun\.outcome, n\.latestTestRun\.freshness\)/);

  assert.equal(en.S.ov.bulk.docTitle('docs/a.md'), 'docs/a.md — open this document in Focus');
  assert.equal(ko.S.ov.bulk.docNodes(1, 0), '정확 1 · 추정 0');
});

test('the label that says where a search row matched is a word of the UI language for all eleven fields', () => {
  // gui/search.py puts one of these field names on every row; the row shows the word, never the raw name. From
  // stage P4 a ChangeSet matches by its ID, reason, approver or a review note, an Edge by its reason.
  const fields = ['key', 'title', 'summary', 'content', 'path', 'unit', 'heading', 'id', 'reason', 'approvedBy', 'note'];
  for (const table of [en.S, ko.S]) assert.deepEqual(Object.keys(table.search.fields).sort(), [...fields].sort());
  for (const field of fields) {
    assert.doesNotMatch(ko.S.search.fields[field], /[A-Za-z]/, `${field}: one scheme, not English for some rows and Korean for others`);
    assert.notEqual(ko.S.search.fields[field], en.S.search.fields[field], field);
  }
  for (const table of [en.S, ko.S]) {
    const words = fields.map((field) => table.search.fields[field]);
    assert.equal(new Set(words).size, fields.length, 'a document heading and a Node title are told apart by the word');
  }
  assert.notEqual(ko.S.search.fields.content, ko.S.search.fields.summary);
});

test('English strings hold no Korean text', () => {
  const source = readFileSync(new URL('../strings.en.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /[가-힣]/);
});

test('the words of the map are gone from both languages, and every word left in the groups it shared is used', () => {
  for (const table of [en.S, ko.S]) {
    for (const key of ['flow', 'filterEdge', 'edgeAll', 'codeColumn', 'movedFile']) assert.equal(table[key], undefined, key); // movedFile: the stand-in file Focus replaced
    for (const key of ['mapLink', 'mapLinkTitle', 'mapBack', 'mapBackTitle']) assert.equal(table.focus[key], undefined, `focus.${key}`);
  }
  // What the modules and index.html name: a word is used when its name stands there after a dot (S.focus.start,
  // F.home, data-s="focus.trail"); the words of the rule and file screens the same way (R.head, F.kind).
  const folder = new URL('../', import.meta.url);
  const text = [...readdirSync(folder).filter((name) => name.endsWith('.mjs') && !name.startsWith('strings.')), 'index.html']
    .map((name) => readFileSync(new URL(name, folder), 'utf8').split('\n').map((line) => line.replace(/(^|\s)\/\/.*$/, '')).join('\n')).join('\n');
  const used = (key) => new RegExp(`[.:"]${key}\\b`).test(text);
  assert.deepEqual(Object.keys(en.S).filter((key) => !used(key)), [], 'every group and top-level word is named');
  for (const [name, group] of [['focus', en.S.focus], ['focus.rule', en.S.focus.rule], ['focus.file', en.S.focus.file]]) {
    assert.deepEqual(Object.keys(group).filter((key) => !used(key)), [], `every word of ${name} is named`);
  }
});

test('one word, one meaning: Korean "묶음" names the input batch of the ledger only, and a group of rows is "그룹"', () => {
  // Every Korean text (a function by its source) at the same place as its English one: where the Korean says
  // 묶음 the English says batch (an input batch, or the state "batched" of a section), never a group of rows.
  const pairs = [];
  const walk = (koValue, enValue, path) => {
    if (typeof koValue === 'string' || typeof koValue === 'function') pairs.push({ path, ko: String(koValue), en: String(enValue) });
    else if (koValue && typeof koValue === 'object') for (const name of Object.keys(koValue)) walk(koValue[name], enValue ? enValue[name] : undefined, path ? `${path}.${name}` : name);
  };
  walk(ko.S, en.S, '');
  const batch = pairs.filter((pair) => pair.ko.includes('묶음'));
  assert.ok(batch.length > 0);
  for (const pair of batch) assert.match(pair.en, /batch/i, `${pair.path}: 묶음 is the input batch`);
  // The groups of rows of the Connections screen and of the Focus screens: their Korean says 그룹.
  const groups = ['focus.opened', 'focus.left', 'focus.cutRows', 'focus.cutWhole', 'focus.groupsLeftOut', 'focus.group.moreTitle', 'focus.group.wholeTitle',
    'focus.group.fileRowsTitle', 'focus.group.closeTitle', 'focus.group.reviewTitle'];
  for (const path of groups) {
    const pair = pairs.find((found) => found.path === path);
    assert.ok(pair, path);
    assert.match(pair.en, /\bgroups?\b/, `${path} speaks of a group of rows`);
    assert.ok(pair.ko.includes('그룹') && !pair.ko.includes('묶음'), `${path}: 그룹`);
  }
  for (const pair of pairs.filter((found) => /\b(in no group|each group|of this group|groups (it|that)|every group)\b/.test(found.en))) {
    assert.doesNotMatch(pair.ko, /묶음/, `${pair.path}: a group of rows is not 묶음`);
  }
  // The Review tab's own batch of decisions keeps its word.
  assert.ok(ko.S.focus.group.reviewTitle.includes('배치'));
});
