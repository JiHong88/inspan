// The rule screen (the Rule scope lens, #focus/rule/<id>) and the file screen (#focus/file/<id>) of the
// Connections tab (focus.mjs), and the ways into them. The server is the stand-in of lens-contract.json
// (lens-standin.mjs: every request and every field read is held to that file); the Node routes are the
// stand-in of focus-contract.json, the lists and Home that of home-contract.json.
import assert from 'node:assert/strict';
import test from 'node:test';

import { FOCUS_ROWS, PAGE, SCOPE_COUNTS, SCOPE_OPENS, fileAddress, fileName, focusAddress, focusCutWords, scopeCounts } from '../focus.mjs';
import { findAddress } from '../find.mjs';
import { S } from '../i18n.mjs';
import { S as EN } from '../strings.en.mjs';
import { S as KO } from '../strings.ko.mjs';
import { settled } from './fake-dom.mjs';
import { mount } from './focus-standin.mjs';
import * as home from './home-standin.mjs';
import { CONTRACT, sample } from './lens-contract.mjs';
import { CONTRACT as SOURCE } from './source-contract.mjs';

const { values } = CONTRACT;
const R = S.focus.rule;
const F = S.focus.file;
const G = S.focus.group;
const L = S.find.list;
const RULE = 'n_rule_api'; // RULE-002 of the samples: a rule with a file that deviates
const texts = (els) => els.map((el) => el.textContent);
// What an element shows, without the words for assistive technology alone.
const seen = (el) => el.childNodes.map((node) => (node.childNodes ? (node.classList.contains('sr-only') ? '' : seen(node)) : node.textContent)).join('');
const nameOf = (el) => (el && el.localName ? `${el.localName}${el.dataset.act ? `[data-act=${el.dataset.act}]` : ''}${el.dataset.at ? `[data-at=${el.dataset.at}]` : ''}` : String(el));
const same = (actual, expected, message) => assert.ok(actual === expected, `${message ? `${message}: ` : ''}${nameOf(actual)} where ${nameOf(expected)} was expected`);
const tabs = (root) => [...root.querySelectorAll('.fx-lenses [role=tab]')];
const onTab = (root) => tabs(root).find((tab) => tab.getAttribute('aria-selected') === 'true');
const scope = (page) => page.root.querySelector('.fx-scope');
const at = (page, act, where) => page.act(act).find((el) => el.dataset.at === where);
// What a count of the scope shows: its name and its number, without the words for assistive technology.
const countText = (el) => el.textContent.replace(/\s+/g, ' ').trim();
const like = (part, fields) => ({ ...structuredClone(part), ...fields });

// A rule answer with more files that deviate than the screen carries: the first 20 rows, and the rest a list.
function manyDeviating(n = 27) {
  const answer = sample('rule', 'a rule with a file that deviates');
  const row = answer.result.deviates.rows[0];
  const c = { follows: 3, deviates: n, mixed: 1, linked: 2, unjudged: 7, boundOutsideScope: 1 };
  const judged = c.follows + c.deviates + c.mixed;
  Object.assign(answer.result, { coverage: { inScope: judged + c.linked + c.unjudged, judged, ...c },
    deviates: { total: n, rows: Array.from({ length: values.deviatesRows }, (_, i) => like(row, { id: `a_dev_${String(i).padStart(3, '0')}`, path: `src/api/dev${String(i).padStart(3, '0')}.ts` })) } });
  return answer;
}

// --- the rule screen -------------------------------------------------------------------------------------

test('the counts of a scope: each but `judged` opens P2\'s list of files of that judgement, and only above 0', () => {
  assert.deepEqual(SCOPE_COUNTS, ['inScope', 'judged', 'follows', 'deviates', 'mixed', 'linked', 'unjudged', 'boundOutsideScope']);
  assert.deepEqual(SCOPE_OPENS, values.coverageOpens, 'lens-contract.json `coverageOpens`');
  const { coverage } = sample('rule', 'a rule with a file that deviates').result;
  assert.deepEqual(scopeCounts(RULE, coverage).map(({ name, n, query }) => [name, n, query]), [
    ['inScope', 14, { kind: 'files', rule: RULE }], ['judged', 5, null], ['follows', 3, { kind: 'files', rule: RULE, judgement: 'follows' }],
    ['deviates', 1, { kind: 'files', rule: RULE, judgement: 'deviates' }], ['mixed', 1, { kind: 'files', rule: RULE, judgement: 'mixed' }],
    ['linked', 2, { kind: 'files', rule: RULE, judgement: 'linked' }], ['unjudged', 7, { kind: 'files', rule: RULE, judgement: 'unjudged' }],
    ['boundOutsideScope', 1, { kind: 'files', rule: RULE, judgement: 'outside' }]]);
  assert.ok(scopeCounts(RULE, { ...coverage, follows: 0 }).find((count) => count.name === 'follows').query === null, 'a 0 opens nothing');
  // A cut answer says what was cut, in words: the texts, the rows of the lists when fewer than 20, and that the counts are whole.
  assert.deepEqual(focusCutWords(null), []);
  assert.deepEqual(focusCutWords({ rows: FOCUS_ROWS, chars: 24 }), [S.focus.cutChars(24), S.focus.cutCounts]);
  assert.deepEqual(focusCutWords({ rows: 12, chars: 16 }), [S.focus.cutChars(16), S.focus.cutLists(12), S.focus.cutCounts]);
  assert.deepEqual(focusCutWords({ rows: 0, chars: 16 }), [S.focus.cutChars(16), S.focus.cutLists(0), S.focus.cutCounts]);
  assert.equal(FOCUS_ROWS, values.rowSteps[0]);
  assert.equal(fileName('src/api/cart.ts'), 'cart.ts');
  assert.equal(fileAddress('a_cart_api'), values.addresses.file.replace('{id}', 'a_cart_api'));
});

test('the rule screen: the rule\'s card beside its scope, read after the Node and only at that lens; every part of the answer is drawn', async (t) => {
  const page = mount(t);
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(page.nav.read(), `#focus/rule/${RULE}`);
  assert.deepEqual(page.srv.order, [`/api/focus/node/${RULE}`, `/api/focus/node/${RULE}/reach?dir=down`, `/api/focus/node/${RULE}/reach?dir=up`, `/api/focus/rule/${RULE}`,
    `/api/focus/node/${RULE}/source`, `/api/find?kind=changes&node=${RULE}&limit=1`], 'the Node first, its ladders, then its scope, then where it came from');
  assert.equal(onTab(page.root).dataset.at, 'scope');
  assert.equal(page.title().textContent, 'API modules keep to the client wrapper', 'the card of the rule');
  const { result } = sample('rule', 'a rule with a file that deviates');
  const box = scope(page);
  assert.equal(box.dataset.state, 'shown');
  assert.equal(box.querySelector('#fx-scope-head').textContent, R.head);
  assert.equal(box.querySelector('.fx-rstatus').textContent, R.status.scoped);
  // The command the server named, as the button that copies it; the page writes none of its own.
  assert.equal(box.querySelector('.cli').getAttribute('title'), `${S.cliTitle}\n${result.cli}`);
  assert.ok(box.querySelector('.fl-cli').textContent.includes(R.prints));
  assert.equal(box.querySelector('.fx-cut'), null, 'an answer that was not cut says nothing of it');
  assert.deepEqual(texts([...box.querySelectorAll('.fx-sglob code')]), result.patterns.rows);
  assert.deepEqual(texts([...box.querySelectorAll('.fx-sissues li')]), result.issues.rows.map((issue) => `${issue.pattern} — ${issue.problem}`));
  // The eight counts, by name and number; a number above 0 is a button that names its rule and what it counts.
  assert.deepEqual(texts([...box.querySelectorAll('.fx-scount')]).map((text) => text.replace(/\s+/g, ' ')),
    SCOPE_COUNTS.map((name) => `${R.count[name]} ${result.coverage[name]}`));
  // Set apart in the text itself, so that a number is not read with the name of the count after it.
  assert.equal(box.querySelector('.fx-scounts').textContent, SCOPE_COUNTS.map((name) => `${R.count[name]} ${result.coverage[name]}`).join(' · '));
  assert.deepEqual(page.act('snum').map((el) => el.dataset.at), ['inScope', 'follows', 'deviates', 'mixed', 'linked', 'unjudged', 'boundOutsideScope'], '`judged` has no list');
  assert.equal(at(page, 'snum', 'unjudged').getAttribute('aria-label'), R.countName(R.count.unjudged, 7));
  assert.equal(box.querySelector('.fx-scount[title]').getAttribute('title'), R.countTitle.inScope);
  // The files that deviate, in full: path, bindings by relation and status symbol, the globs that matched.
  const [row] = result.deviates.rows;
  const dev = box.querySelector('.fx-sfile');
  assert.equal(dev.querySelector('.fx-path').textContent, row.path);
  assert.equal(seen(dev.querySelector('.fx-bwhy')), `${S.focus.relation.deviates} ●, ${S.focus.relation.implements} ◌fetchAll · ${L.why.glob} src/api/**`);
  assert.ok(dev.querySelector('.fx-bwhy').textContent.includes(S.edgeStatus.suggested), 'each symbol has its word');
  assert.equal(box.querySelector('[data-act=alldev]'), null, 'every file that deviates is here');
  // The files not judged, by folder.
  assert.deepEqual(texts([...box.querySelectorAll('.fx-sunj .fx-folder')]), [`src/api${G.files(5)}`, `src/hooks/cart.ts${G.files(1)}`, `${G.restOf('src')}${G.files(1)}`]);
  assert.equal(page.live(), R.opened('RULE-002 API modules keep to the client wrapper', 14, 1), 'a screen reader hears what opened');
  page.done();
});

test('the rule screen for each sample of the contract: no glob, no command, a Node that is no rule, and a cut answer', async (t) => {
  // A rule whose scope cannot be used, in a model Core refuses: its issue (a value that is no text), no command.
  let page = mount(t);
  await page.open(focusAddress('n_rule_prose', 'scope'));
  let box = scope(page);
  assert.equal(box.querySelector('.fx-rstatus').textContent, R.status.invalid_scope);
  assert.equal(box.querySelector('.fl-cli').textContent, L.noCommand);
  assert.equal(box.querySelector('.cli'), null);
  assert.equal(box.querySelector('.fx-sglob'), null);
  assert.ok(box.querySelector('.fx-sglobs').textContent.includes(R.noPatterns));
  assert.equal(box.querySelector('.fx-sissues li').textContent, `${R.notText} — appliesTo is not a list of path globs`);
  assert.deepEqual(page.act('snum'), [], 'every count is 0: text');
  assert.ok(box.textContent.includes(R.noDeviates) && box.textContent.includes(R.noUnjudged));
  page.done();
  // A Node that is no rule: words, the files bound to it (outside any scope), and the way to its Connections.
  page = mount(t);
  await page.open(focusAddress('n_api_cart', 'scope'));
  box = scope(page);
  assert.equal(box.querySelector('.fx-rempty').textContent, R.unscoped('API-004 Cart API'));
  assert.equal(box.querySelector('.fx-sglobs'), null, 'no globs, no counts of a scope it does not have');
  assert.deepEqual(page.act('snum').map((el) => [el.dataset.at, el.textContent]), [['boundOutsideScope', '2']]);
  await page.press(page.act('snum')[0]);
  assert.deepEqual(page.calls.lists, [{ kind: 'files', rule: 'n_api_cart', judgement: 'outside' }], 'P2\'s list takes any Node');
  assert.deepEqual(tabs(page.root).map((tab) => tab.dataset.at), ['connections', 'down', 'up', 'scope', 'source'], 'the lens of its address stays offered');
  await page.press(page.act('connections')[0]);
  assert.equal(page.act('connections')[0], undefined);
  assert.equal(page.nav.read(), focusAddress('n_api_cart'));
  assert.equal(onTab(page.root).dataset.at, 'connections');
  assert.deepEqual(tabs(page.root).map((tab) => tab.dataset.at), ['connections', 'down', 'up', 'source'], 'a Node that is no rule offers no Rule scope of its own');
  same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the heading');
  page.done();
  // The cut answer: shorter texts and lists, said in words; the counts are whole and each opens its list.
  page = mount(t);
  const cut = sample('rule', 'a rule of many files, cut to stay within the cap');
  page.srv.lens.rule(cut);
  await page.open(focusAddress(RULE, 'scope'));
  box = scope(page);
  assert.equal(box.querySelector('.fx-cut').textContent, [S.focus.cutChars(16), S.focus.cutLists(12), S.focus.cutCounts].join(' '));
  assert.deepEqual(texts([...box.querySelectorAll('.fx-sdevrows .fx-path')]), cut.result.deviates.rows.map((row) => row.path));
  assert.equal(box.querySelector('.fx-sdevrows .pill').textContent, G.condition.stale);
  assert.equal(at(page, 'snum', 'unjudged').textContent, '2000');
  page.done();
});

test('a deprecated rule says why it has no scope', async (t) => {
  const page = mount(t);
  const answer = sample('rule', 'a Node that is not a rule');
  Object.assign(answer.result, { target: { ...sample('rule', 'a rule with a file that deviates').result.target, lifecycle: 'deprecated' }, status: 'scoped',
    patterns: { total: 1, rows: ['src/api/**'] } });
  answer.result.cli = sample('rule', 'a rule with a file that deviates').result.cli;
  page.srv.lens.rule(answer);
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(scope(page).querySelector('.fx-rstatus').textContent, `${R.status.scoped} ${R.deprecated}`);
  page.done();
});

test('the files that deviate: each row opens its file, and more than 20 of them leads to the list of them all', async (t) => {
  const page = mount(t);
  page.srv.lens.rule(manyDeviating(27));
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(page.act('dev').length, values.deviatesRows);
  assert.equal(page.act('alldev')[0].textContent, R.allDeviates(27));
  await page.press(page.act('alldev')[0]);
  assert.deepEqual(page.calls.lists, [{ kind: 'files', rule: RULE, judgement: 'deviates' }]);
  // A row of a file: the file's screen, as a new entry; the details show no Node.
  const hashes = page.nav.hashes().length;
  await page.press(at(page, 'dev', '3'));
  assert.equal(page.nav.read(), '#focus/file/a_dev_003');
  assert.equal(page.nav.hashes().length, hashes + 1);
  assert.deepEqual(page.calls.targets.at(-1), null);
  assert.equal(page.title().textContent, F.unknown, 'a file the stand-in does not have: the server\'s 404, said');
  await page.back();
  assert.equal(page.nav.read(), `#focus/rule/${RULE}`);
  assert.equal(onTab(page.root).dataset.at, 'scope');
  assert.equal(scope(page).dataset.state, 'shown');
  // A press by a pointer that left the keyboard nowhere (on the page body): the file's heading takes it.
  document.activeElement = document.body;
  at(page, 'dev', '4').click();
  await settled();
  assert.equal(page.nav.read(), '#focus/file/a_dev_004');
  same(document.activeElement, page.title(), 'the heading of the file');
  page.done();
});

test('each count of a rule\'s scope opens the list of files of that rule and judgement, whose total is the count; Back returns to the scope', async (t) => {
  const page = home.mount(t, { hash: '#focus/rule/n_rule_000' });
  await page.read();
  const box = page.focusRoot.querySelector('.fx-scope');
  assert.equal(box.dataset.state, 'shown');
  const numbers = page.all('[data-act=snum]', page.focusRoot);
  assert.deepEqual(numbers.map((el) => el.dataset.at), ['inScope', 'follows', 'deviates', 'mixed', 'linked', 'unjudged', 'boundOutsideScope']);
  for (const name of numbers.map((el) => el.dataset.at)) {
    const button = page.all('[data-act=snum]', page.focusRoot).find((el) => el.dataset.at === name);
    const n = Number(button.textContent);
    await page.press(button);
    const judgement = SCOPE_OPENS[name];
    assert.equal(page.nav.read(), `#find/files?rule=n_rule_000${judgement ? `&judgement=${judgement}` : ''}`, name);
    assert.equal(page.findRoot.querySelector('.fl-total b').textContent, L.total.files(n), `${name}: the list has as many files as the count says`);
    await page.back();
    assert.equal(page.nav.read(), '#focus/rule/n_rule_000');
    assert.equal(page.focusRoot.querySelector('.fx-scope').dataset.state, 'shown', name);
  }
  // The list's subject leads back to the scope, and a file that deviates to its screen.
  await page.press(page.all('[data-act=snum]', page.focusRoot).find((el) => el.dataset.at === 'deviates'));
  await page.press(page.all('[data-act=subject]', page.findRoot)[0]);
  assert.equal(page.nav.read(), '#focus/rule/n_rule_000');
  await page.press(page.all('[data-act=dev]', page.focusRoot)[0]);
  assert.equal(page.nav.read(), '#focus/file/a_file_000');
  assert.equal(page.focusRoot.querySelector('h3[data-act=title]').textContent, 'frontend/src/a_file_000.ts');
  assert.deepEqual(page.calls.failures, []);
  page.done();
});

test('a scope that could not be read: the error and [Try again], which keeps the keyboard at the head of the lens', async (t) => {
  const page = mount(t);
  page.srv.errors.set(`${RULE}/rule`, { code: 'NETWORK', message: 'no connection' });
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(scope(page).dataset.state, 'failed');
  assert.deepEqual(page.calls.failures, ['NETWORK']);
  page.srv.errors.clear();
  await page.press(page.act('sretry')[0]);
  assert.equal(scope(page).dataset.state, 'shown');
  same(page.dom.document.activeElement, page.root.querySelector('#fx-scope-head'));
  page.done();
});

test('a rule\'s scope is asked once its Node is drawn, also when the address turns to the Rule scope lens while the Node is read', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(focusAddress(RULE));
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(page.nav.read(), `#focus/rule/${RULE}`);
  assert.ok(!page.srv.paths().includes(`/api/focus/rule/${RULE}`), 'not while the Node is read');
  await page.srv.free();
  assert.deepEqual(page.srv.paths().filter((path) => path === `/api/focus/rule/${RULE}`), [`/api/focus/rule/${RULE}`], 'then once');
  assert.equal(scope(page).dataset.state, 'shown');
  page.done();
});

test('Back, Forward or an address to the Rule scope lens of the Node on screen reads its scope when it is not held, and never leaves it at "Reading"', async (t) => {
  const asks = (page) => page.srv.paths().filter((path) => path === `/api/focus/rule/${RULE}`).length;
  const ends = (page, words) => {
    assert.equal(page.nav.read(), `#focus/rule/${RULE}`, words);
    assert.equal(onTab(page.root).dataset.at, 'scope', words);
    assert.equal(scope(page).dataset.state, 'shown', words);
    assert.equal(scope(page).getAttribute('aria-busy'), 'false', words);
  };
  // Back: the scope went with the Node left, and the rule's address comes back on the Node already on screen.
  const back = mount(t);
  await back.open(focusAddress(RULE, 'scope'));
  await back.press(at(back, 'lens', 'connections'));
  await back.open(focusAddress('n_api_order'));
  await back.back(); // the rule at Connections: its Node is read again, and no scope is asked at that lens
  assert.equal(asks(back), 1);
  await back.back(); // the rule's address
  ends(back, 'Back');
  assert.equal(asks(back), 2, 'asked again');
  back.done();
  // Forward: the model was read again under the Connections lens, so the scope is no longer held.
  const forward = mount(t);
  await forward.open(focusAddress(RULE));
  await forward.press(at(forward, 'lens', 'scope'));
  await forward.back();
  forward.screen.reload();
  await settled();
  assert.equal(asks(forward), 1);
  await forward.back(1);
  ends(forward, 'Forward');
  assert.equal(asks(forward), 2, 'asked again');
  forward.done();
  // An address: the rule's address typed or followed while its Node is on screen at Connections.
  const typed = mount(t);
  await typed.open(focusAddress(RULE));
  assert.equal(asks(typed), 0);
  await typed.open(focusAddress(RULE, 'scope'));
  ends(typed, 'an address');
  assert.equal(asks(typed), 1);
  typed.done();
});

test('a scope asked before the model was read again does nothing when it comes after: the scope asked since is the one drawn', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(focusAddress(RULE, 'scope'));
  await page.srv.release(); // the Node
  assert.deepEqual(page.srv.waiting.map((call) => call.path), [`/api/focus/rule/${RULE}`]);
  page.screen.reload(); // "model changed": the Node and its scope are read again
  await settled();
  await page.srv.release(1); // the Node again
  assert.deepEqual(page.srv.waiting.map((call) => call.path), [`/api/focus/rule/${RULE}`, `/api/focus/rule/${RULE}`]);
  const older = sample('rule', 'a rule with a file that deviates');
  older.gui.snapshotHash = 'e'.repeat(64);
  page.srv.lens.rule(older);
  const said = page.live();
  await page.srv.release(0); // the answer to the first ask, late
  assert.equal(scope(page).dataset.state, 'reading', 'not drawn');
  assert.equal(page.live(), said, 'not said');
  assert.ok(!page.calls.snapshots.includes('e'.repeat(64)), 'and its snapshot is not taken for the page\'s');
  page.srv.lens.rule(sample('rule', 'a rule with a file that deviates'));
  await page.srv.free();
  assert.equal(scope(page).dataset.state, 'shown');
  page.done();
});

test('a late answer of a scope does nothing, and a scope of another snapshot lights "model changed"', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(focusAddress(RULE, 'scope'));
  await page.srv.release(); // the Node
  assert.ok(page.srv.paths().includes(`/api/focus/rule/${RULE}`), 'the scope is asked once the Node is drawn');
  await page.open(focusAddress('n_ux_outbound'));
  await page.srv.free();
  assert.equal(page.nav.read(), focusAddress('n_ux_outbound'));
  assert.equal(scope(page), null, 'the answer of a rule the screen left is not drawn');
  assert.ok(!page.live().includes('RULE-002'), 'and not said');
  assert.equal(page.screen.scope, null);
  // Back to the rule: its scope is asked again, and it comes from another snapshot.
  const other = sample('rule', 'a rule with a file that deviates');
  other.gui.snapshotHash = 'f'.repeat(64);
  page.srv.lens.rule(other);
  await page.back();
  assert.equal(scope(page).dataset.state, 'shown');
  assert.ok(page.calls.snapshots.includes('f'.repeat(64)), 'the scope\'s snapshot is told to the page');
  page.done();
});

// --- the file screen -------------------------------------------------------------------------------------

test('the file screen: path, units, the Nodes bound to it by layer with relation and status, and the rules of its path with its judgement and the command', async (t) => {
  const page = mount(t);
  await page.open(fileAddress('a_cart_api'));
  const { result } = sample('file', 'a file with units, Nodes of two layers and two rules');
  assert.deepEqual(page.srv.paths(), ['/api/focus/file/a_cart_api'], 'the file alone: no Node, no ladder');
  assert.equal(page.title().textContent, result.target.path);
  assert.equal(page.path(), `${S.focus.home} cart.ts`, 'the path walked: the start, then the file');
  assert.equal(page.bar.querySelector('[aria-current=location] .sr-only').textContent, `${F.kind} `, 'named a file for assistive technology');
  assert.equal(page.live(), F.opened(result.target.path, 2));
  assert.deepEqual(page.calls.targets, [], 'the details show no Node');
  assert.deepEqual(texts([...page.root.querySelectorAll('.fx-units .fx-unit')]), result.units.rows);
  // The groups by layer, each with its counts by symbol and its relations; a row is a binding.
  const groups = page.all('.fx-fbound .fx-fgroup');
  assert.deepEqual(groups.map((el) => el.dataset.key), ['L4', 'L6']);
  assert.equal(seen(groups[0].querySelector('.fx-gcount')), '●2 ◌1');
  assert.ok(groups[0].querySelector('.fx-gtypes').textContent.endsWith(`${S.focus.relation.implements} 2 · ${S.focus.relation.consumes} 1`));
  assert.ok(groups[1].querySelector('.fx-line.dotted'), 'suggested only: a dotted line');
  const rows = [...groups[0].querySelectorAll('[data-act=frow]')];
  assert.deepEqual(rows.map((el) => el.dataset.at), ['L4/0', 'L4/1', 'L4/2']);
  assert.equal(rows[0].querySelector('.fx-st').textContent, '●');
  assert.equal(rows[2].querySelector('.fx-st').textContent, '◌');
  assert.deepEqual(rows.map((el) => el.querySelector('.fx-type').textContent), [S.focus.relation.implements, S.focus.relation.implements, S.focus.relation.consumes]);
  assert.deepEqual(rows.map((el) => (el.querySelector('.fx-unit') || {}).textContent), ['addItem', 'removeItem', undefined]);
  assert.equal(rows[1].querySelector('.fx-nodepath').textContent, '/content/operations/1');
  assert.equal(page.act('fmore').length, 0, 'every binding is here: no +N');
  // The rules: the summary, each rule with the judgement of this file and why it applies, and the command with where its number is.
  const rules = page.root.querySelector('.fx-frules');
  assert.ok(rules.textContent.includes(F.summary(result.rules.summary)));
  assert.deepEqual(texts([...rules.querySelectorAll('[data-act=frow] .fx-type')]), [L.judgement.follows, L.judgement.deviates]);
  assert.deepEqual(texts([...rules.querySelectorAll('.fx-bwhy')]).map((text) => text.split(' · ')[0]), [`${F.inScope} src/api/**`, F.outside]);
  assert.equal(rules.querySelector('.cli').getAttribute('title'), `${S.cliTitle}\n${result.cli}`);
  assert.ok(rules.querySelector('.fl-cli').textContent.includes(L.field('summary.rules')));
  page.done();
});

test('a Node of the file\'s screen opens with the lens of a walk, a new path, and the details on its Code tab with the file marked', async (t) => {
  const page = mount(t);
  await page.open(fileAddress('a_cart_api'));
  for (const [where, id] of [['L6/0', 'n_feat_cart'], ['rules/0', RULE]]) {
    await page.open(fileAddress('a_cart_api'));
    await page.press(at(page, 'frow', where));
    assert.equal(page.nav.read(), focusAddress(id), `${where}: Connections, the lens of a walk`);
    assert.deepEqual(page.calls.lenses.at(-1), { kind: 'node', layer: where === 'L6/0' ? 'L6' : 'L5', entry: 'walk' });
    assert.equal(page.screen.trail.length, 1, 'a new path');
    assert.deepEqual(page.calls.details.at(-1), [id, { tab: 'code', file: 'src/api/cart.ts' }]);
    same(page.dom.document.activeElement, page.title(), 'the keyboard goes to the Node\'s heading');
    await page.back();
    assert.equal(page.title().textContent, 'src/api/cart.ts', 'Back returns to the file');
  }
  page.done();
});

test('the file screen for each other sample: no binding, a cut answer, and a file whose rules Core cannot judge', async (t) => {
  let page = mount(t);
  await page.open(fileAddress('a_notes'));
  assert.equal(page.title().textContent, 'src/api/notes.ts');
  assert.deepEqual(texts(page.all('.fx-file > .meta .pill')), [F.kind, G.condition.stale]);
  assert.ok(page.root.querySelector('.fx-fbound').textContent.includes(F.noBound));
  assert.ok(page.root.querySelector('.fx-units').textContent.includes(F.noUnits));
  assert.deepEqual(texts([...page.root.querySelectorAll('.fx-frules [data-act=frow] .fx-type')]), [L.judgement.unjudged]);
  assert.equal(page.live(), F.opened('src/api/notes.ts', 0));
  page.done();
  // Core cannot judge the rules: said, with what can be done, and no command.
  page = mount(t);
  await page.open(fileAddress('a_ghost'));
  const rules = page.root.querySelector('.fx-frules');
  assert.equal(rules.querySelector('.fx-rempty').textContent, F.rulesNull);
  assert.ok(rules.textContent.includes(F.rulesNullLead));
  assert.equal(rules.querySelector('.cli'), null);
  assert.ok(page.root.querySelector('.fx-left').textContent, F.unreadable(1));
  await page.press(rules.querySelector('[data-act=broken]'));
  assert.deepEqual(page.calls.lists, [{ kind: 'broken' }]);
  page.done();
  // The cut answer: the cut said in words, and every list opened from its +N.
  page = mount(t);
  const cut = sample('file', 'a file of a long path bound to many Nodes, cut to stay within the cap');
  page.srv.lens.file(cut);
  await page.open(fileAddress('a_wide'));
  const { result } = cut;
  assert.equal(page.root.querySelector('.fx-cut').textContent, focusCutWords(result.cut).join(' '));
  assert.equal(at(page, 'fmore', 'L3').textContent, G.more(300 - result.groups[0].rows.length));
  assert.equal(at(page, 'fmore', 'units').textContent, G.more(400 - result.units.rows.length));
  assert.deepEqual(texts(page.all('.fx-file > .meta .pill')), [F.kind, G.condition.dead]);
  assert.equal(page.path(), `${S.focus.home} ${fileName(result.target.path)}`);
  page.done();
});

test('an id that names no file, a Node\'s id, a broken record and a failed read: each said in words, with a way on', async (t) => {
  for (const id of ['a_nobody_here', RULE]) {
    const page = mount(t);
    await page.open(fileAddress(id));
    assert.equal(page.title().textContent, F.unknown, id);
    assert.ok(page.root.textContent.includes(F.unknownLead));
    assert.deepEqual(page.calls.failures, [], 'the server\'s answer, not a failure');
    await page.press(page.act('search')[0]);
    assert.equal(page.calls.search, 1);
    await page.press(page.act('asnode')[0]);
    assert.equal(page.nav.read(), focusAddress(id), 'the id opened as a Node');
    assert.equal(page.title().textContent, id === RULE ? 'API modules keep to the client wrapper' : S.focus.unknown);
    page.done();
  }
  let page = mount(t);
  page.srv.errors.set('a_cart_api/file', { code: 'BROKEN_RECORD', message: 'artifact record is broken', status: 400 });
  await page.open(fileAddress('a_cart_api'));
  assert.equal(page.title().textContent, F.broken);
  assert.ok(page.root.textContent.includes('BROKEN_RECORD'));
  await page.press(page.act('broken')[0]);
  assert.deepEqual(page.calls.lists, [{ kind: 'broken' }]);
  page.done();
  page = mount(t);
  page.srv.errors.set('a_cart_api/file', { code: 'NETWORK', message: 'no connection' });
  await page.open(fileAddress('a_cart_api'));
  assert.equal(page.title().textContent, 'a_cart_api');
  assert.deepEqual(page.calls.failures, ['NETWORK']);
  page.srv.errors.clear();
  await page.press(page.act('retry')[0]);
  assert.equal(page.title().textContent, 'src/api/cart.ts');
  page.done();
});

test('a list of the file opened into pages of 50: +N, the pager, Fold, and the keyboard where the press left it', async (t) => {
  const page = mount(t);
  const cut = sample('file', 'a file of a long path bound to many Nodes, cut to stay within the cap');
  const [first] = cut.result.groups[0].rows;
  const L3 = Array.from({ length: 300 }, (_, i) => like(first, { unit: i ? `u${String(i).padStart(3, '0')}` : null }));
  page.srv.lens.file(cut, { L3, units: Array.from({ length: 400 }, (_, i) => ({ name: `unit${String(i).padStart(3, '0')}` })) });
  await page.open(fileAddress('a_wide'));
  await page.press(at(page, 'fmore', 'L3'));
  assert.equal(page.srv.paths().at(-1), `/api/focus/file/a_wide/group?group=L3&offset=0&limit=${PAGE}`);
  const box = () => page.all('.fx-fgroup').find((el) => el.dataset.key === 'L3');
  assert.equal(box().querySelectorAll('[data-act=frow]').length, PAGE);
  same(page.dom.document.activeElement, at(page, 'frows', 'L3'), 'the keyboard goes to the rows that came');
  assert.equal(box().querySelector('.fx-pager [role=status]').textContent, G.range(1, 50, 300));
  await page.press(at(page, 'fnext', 'L3'));
  assert.equal(page.srv.paths().at(-1), `/api/focus/file/a_wide/group?group=L3&offset=50&limit=${PAGE}`);
  assert.equal(box().querySelector('.fx-pager [role=status]').textContent, G.range(51, 100, 300));
  same(page.dom.document.activeElement, at(page, 'fnext', 'L3'), 'the pager keeps the keyboard');
  await page.press(at(page, 'fprev', 'L3'));
  assert.equal(at(page, 'fprev', 'L3').getAttribute('aria-disabled'), 'true', 'no page before the first');
  // Another list opened folds this one; Fold returns to the first rows and the keyboard to +N.
  await page.press(at(page, 'fmore', 'units'));
  assert.equal(page.all('.fx-units [data-act=frows]').length, 1);
  assert.equal(at(page, 'fmore', 'L3').getAttribute('aria-expanded'), 'false');
  await page.press(at(page, 'fclose', 'units'));
  same(page.dom.document.activeElement, at(page, 'fmore', 'units'));
  assert.equal(page.all('.fx-units .fx-unitrow').length, cut.result.units.rows.length);
  // A page that could not be read: the error and [Try again] in the list's foot.
  page.srv.errors.set('a_wide/fileGroup', { code: 'NETWORK', message: 'no connection' });
  await page.press(at(page, 'fmore', 'L3'));
  same(page.dom.document.activeElement, at(page, 'fretry', 'L3'));
  page.srv.errors.clear();
  await page.press(at(page, 'fretry', 'L3'));
  assert.equal(box().querySelectorAll('[data-act=frow]').length, PAGE);
  page.done();
});

test('a page of the rules of a file whose rows carry fewer bindings says so, and +N counts the rest', async (t) => {
  const page = mount(t);
  const pageSample = sample('fileGroup', 'the rules of a path whose rows carry fewer bindings to stay within the cap');
  const [row] = pageSample.result.rows;
  const file = sample('file', 'a file with units, Nodes of two layers and two rules');
  const whole = like(row, { bindings: Array.from({ length: values.bindingsMax }, () => ({ ...row.bindings[0], unit: null })) });
  file.result.target = { id: 'a_order_299', path: 'src/order/299/service.py', condition: null };
  file.result.rules = { total: 60, summary: { rules: 60, scoped: 60, judged: 60, follows: 0, deviates: 60, unjudged: 0, boundOutsideScope: 0 },
    rows: Array.from({ length: values.rulesMax }, () => structuredClone(whole)) };
  file.result.cli = file.result.cli.replace('src/api/cart.ts', 'src/order/299/service.py');
  page.srv.lens.file(file);
  page.srv.lens.page(like(pageSample, { result: { ...pageSample.result, offset: 0, rows: Array.from({ length: PAGE }, () => structuredClone(row)) } }));
  await page.open(fileAddress('a_order_299'));
  await page.press(at(page, 'fmore', 'rules'));
  const rules = page.root.querySelector('.fx-frules');
  assert.equal(rules.querySelector('.fx-cut').textContent, F.pageCut(16, 1));
  assert.match(EN.focus.file.pageCut(16, 1), /at most 1 binding\b/);
  assert.match(KO.focus.file.pageCut(16, 3), /바인딩은 3개까지만/);
  assert.notEqual(F.pageCut(16, 0), F.pageCut(16, 1), 'a page whose texts alone were cut says less');
  assert.ok(rules.querySelector('.fx-bwhy').textContent.endsWith(L.whyMore.more(6)), 'one binding shown, 6 more counted');
  page.done();
});

test('a late answer of a file or of a page of it does nothing; a file of another snapshot lights "model changed"', async (t) => {
  const page = mount(t);
  page.srv.hold();
  await page.open(fileAddress('a_cart_api'));
  assert.equal(page.root.querySelector('.fx-file.reading .fx-reading').textContent, F.reading);
  assert.equal(page.root.getAttribute('aria-busy') ?? page.screen.body.getAttribute('aria-busy'), 'true');
  await page.open(fileAddress('a_notes'));
  await page.srv.release(1); // the second file first
  assert.equal(page.title().textContent, 'src/api/notes.ts');
  await page.srv.free(); // then the first: too late
  assert.equal(page.title().textContent, 'src/api/notes.ts');
  assert.equal(page.live(), F.opened('src/api/notes.ts', 0));
  // A page asked, then folded before it came.
  await page.open(fileAddress('a_cart_api'));
  page.srv.lens.file(sample('file', 'a file with units, Nodes of two layers and two rules'), { L4: Array.from({ length: 60 }, () => sample('fileGroup', 'the bindings of one layer').result.rows[0]) });
  page.srv.hold();
  // The group L4 has every row on the screen: open it with its heading's list through the route all the same.
  page.screen.expandGroup(page.screen.other, 'L4', page.screen.otherRoute({ group: 'L4' }), 0);
  await settled();
  page.screen.foldGroup(page.screen.other);
  await page.srv.free();
  assert.equal(page.screen.other.open, null, 'the page that came after Fold is not drawn');
  // Another snapshot.
  const other = sample('file', 'a file with no binding, in the scope of a rule');
  other.gui.snapshotHash = 'e'.repeat(64);
  page.srv.lens.file(other);
  await page.open(fileAddress('a_notes'));
  assert.ok(page.calls.snapshots.includes('e'.repeat(64)), 'the file\'s snapshot is told to the page');
  page.done();
});

test('every control of both screens is a button the keyboard reaches; nothing that is pressed is a bare element', async (t) => {
  const page = mount(t);
  for (const hash of [focusAddress(RULE, 'scope'), fileAddress('a_cart_api'), fileAddress('a_ghost'), fileAddress('a_nobody_here')]) {
    await page.open(hash);
    const pressed = page.all('[data-act]').filter((el) => el.listeners && el.listeners.click);
    assert.ok(pressed.length > 2, hash);
    for (const el of pressed) assert.ok(el.localName === 'button' && el.getAttribute('tabindex') !== '-1' || el.getAttribute('role') === 'tab', `${hash}: ${nameOf(el)}`);
    for (const el of page.all('[tabindex="-1"]').filter((found) => found.getAttribute('role') !== 'tab')) { // a lens not shown: the arrows reach it
      assert.ok(!(el.listeners && el.listeners.click), `${hash}: ${nameOf(el)} is a heading or a list, not a control`);
    }
  }
  page.done();
});

test('a file of a list of the reach opens its screen, and Back returns to the list', async (t) => {
  const hash = findAddress({ kind: 'reach', node: 'n_ux_outbound', dir: 'down', mark: 'files' });
  const page = home.mount(t, { hash });
  await page.read();
  const paths = texts(page.all('.fl-file > .fl-path', page.findRoot));
  assert.ok(paths.length > 1);
  const button = page.all('[data-act=file]', page.findRoot)[1];
  assert.equal(button.textContent, paths[1]);
  await page.press(button);
  assert.match(page.nav.read(), /^#focus\/file\/a_n_ux_outbound_down_/);
  assert.equal(page.calls.addresses.at(-1), page.nav.read());
  assert.equal(page.focusRoot.querySelector('h3[data-act=title]').textContent, `frontend/src/${page.nav.read().split('/').pop()}.ts`);
  await page.back();
  assert.equal(page.nav.read(), hash);
  assert.deepEqual(page.calls.failures, []);
  page.done();
});

// --- the caps the page holds whatever an answer carries ---------------------------------------------------
// The server sets the caps and its answers keep them (the stand-in faults an answer that does not); the page
// holds them as well (focus.mjs LENS_CAPS, held to the contract in lens.test.mjs), and its ways to the rest
// name the answer's totals.

// The stand-in says the answer is over a cap of the contract; the page read no field the answer lacks and no listener threw.
const overCap = (page) => {
  assert.ok(page.srv.faults.length > 0, 'the answer is over a cap of the contract');
  assert.deepEqual(page.srv.faults.filter((fault) => /^(the page read|a listener threw)/.test(fault)), []);
};
const pad3 = (n) => String(n).padStart(3, '0');
// The rule's scope of an answer `change` made longer than the contract allows, drawn at the Rule scope lens.
async function overRule(t, change) {
  const page = mount(t);
  const answer = sample('rule', 'a rule with a file that deviates');
  change(answer.result);
  page.srv.lens.rule(answer);
  await page.open(focusAddress(RULE, 'scope'));
  assert.equal(scope(page).dataset.state, 'shown');
  return { page, box: scope(page) };
}
// The file screen of an answer `change` made longer than the contract allows.
async function overFile(t, change) {
  const page = mount(t);
  const answer = sample('file', 'a file with units, Nodes of two layers and two rules');
  change(answer.result);
  page.srv.lens.file(answer);
  await page.open(fileAddress(answer.result.target.id));
  return { page, screen: page.root.querySelector('.fx-file'), result: answer.result };
}

test('the Rule scope draws 20 globs whatever the answer carries, and says how many more', async (t) => {
  const { page, box } = await overRule(t, (result) => { result.patterns = { total: 25, rows: Array.from({ length: 25 }, (_, i) => `src/p${i}/**`) }; });
  assert.equal(box.querySelectorAll('.fx-sglob > li').length, values.patternsMax);
  assert.ok(texts(box.querySelectorAll('.fx-sglobs .note')).includes(R.moreRows(25 - values.patternsMax)));
  overCap(page);
});

test('the Rule scope draws 10 scope issues whatever the answer carries, and says how many more', async (t) => {
  const { page, box } = await overRule(t, (result) => { result.issues = { total: 12, rows: Array.from({ length: 12 }, (_, i) => ({ pattern: `see page ${i}`, problem: 'prose' })) }; });
  assert.equal(box.querySelectorAll('.fx-sissues li').length, values.issuesMax);
  assert.ok(texts(box.querySelectorAll('.fx-sissues .note')).includes(R.moreRows(12 - values.issuesMax)));
  overCap(page);
});

test('the Rule scope draws 20 files that deviate whatever the answer carries; the way to all of them names the answer\'s total', async (t) => {
  const { page, box } = await overRule(t, (result) => {
    const row = result.deviates.rows[0];
    result.deviates.rows = Array.from({ length: 25 }, (_, i) => like(row, { id: `a_dev_${pad3(i)}`, path: `src/api/dev${pad3(i)}.ts` }));
    result.deviates.total = 25;
    Object.assign(result.coverage, { deviates: 25, judged: 29, inScope: 38 });
  });
  assert.equal(box.querySelectorAll('.fx-sdevrows > li').length, values.deviatesRows);
  const [all] = page.act('alldev');
  assert.equal(all.textContent, R.allDeviates(25));
  await page.press(all);
  assert.deepEqual(page.calls.lists.slice(-1), [{ kind: 'files', rule: RULE, judgement: 'deviates' }]);
  overCap(page);
});

test('the Rule scope draws 6 folders of the files not judged whatever the answer carries, and says how many more', async (t) => {
  const { page, box } = await overRule(t, (result) => {
    result.unjudged.folders = Array.from({ length: 9 }, (_, i) => ({ path: `src/f${i}`, files: i < 7 ? 1 : 0, rest: false }));
  });
  const section = box.querySelector('.fx-sunj');
  assert.equal(section.querySelectorAll('.fx-folder').length, values.foldersMax);
  assert.ok(texts(section.querySelectorAll('.note')).includes(R.moreRows(9 - values.foldersMax)));
  overCap(page);
});

test('a row names 6 bindings whatever the answer carries, and the rest as +N of its total', async (t) => {
  const { page, box } = await overRule(t, (result) => {
    const row = result.deviates.rows[0];
    row.bindings = Array.from({ length: 9 }, (_, i) => ({ relation: 'deviates', status: 'confirmed', unit: `unit${i}` }));
    row.bindingTotal = 11;
  });
  const why = box.querySelector('.fx-sdevrows .fx-bwhy');
  assert.equal(why.querySelectorAll('.fx-st').length, values.bindingsMax);
  assert.deepEqual(texts(why.querySelectorAll('.fx-unit')), Array.from({ length: values.bindingsMax }, (_, i) => `unit${i}`));
  assert.ok(why.textContent.includes(` ${L.whyMore.more(11 - values.bindingsMax)}`));
  overCap(page);
});

test('a file that deviates names 3 of the globs that put it in the scope whatever the answer carries, and the rest as +N', async (t) => {
  const { page, box } = await overRule(t, (result) => {
    const row = result.deviates.rows[0];
    row.why = { ...row.why, matched: ['a/**', 'b/**', 'c/**', 'd/**', 'e/**'], matchedTotal: 6 };
  });
  const why = box.querySelector('.fx-sdevrows .fx-bwhy');
  assert.deepEqual(texts(why.querySelectorAll('code')).filter((text) => text.endsWith('/**')), ['a/**', 'b/**', 'c/**'].slice(0, values.matchedMax));
  assert.ok(why.textContent.includes(` ${L.whyMore.more(6 - values.matchedMax)}`));
  // The stand-in's contract check does not count the globs of a row, so only its other faults are read here.
  assert.deepEqual(page.srv.faults.filter((fault) => /^(the page read|a listener threw)/.test(fault)), []);
});

test('a closed layer group of a file draws 6 rows whatever the answer carries; +N names the rest of its total', async (t) => {
  const { page, screen } = await overFile(t, (result) => {
    const group = result.groups[0];
    group.rows = Array.from({ length: 9 }, (_, i) => like(group.rows[0], { unit: `u${i}` }));
    Object.assign(group, { total: 9, confirmed: 9, suggested: 0, relations: { implements: 9 } });
  });
  const group = screen.querySelector('.fx-fgroup[data-key=L4]');
  assert.equal(group.querySelectorAll('.fx-rows > li').length, values.groupRows);
  assert.equal(group.querySelector('[data-act=fmore]').textContent, G.more(9 - values.groupRows));
  overCap(page);
});

test('a file\'s units are drawn 20 at most whatever the answer carries; +N names the rest of their total', async (t) => {
  const { page, screen } = await overFile(t, (result) => { result.units = { total: 25, rows: Array.from({ length: 25 }, (_, i) => `u${i}`) }; });
  assert.equal(screen.querySelectorAll('.fx-unitrow').length, values.unitsMax);
  assert.equal(screen.querySelector('.fx-fgroup[data-key=units] [data-act=fmore]').textContent, G.more(25 - values.unitsMax));
  overCap(page);
});

test('the rules of a file\'s path are drawn 20 at most whatever the answer carries; +N names the rest of their total', async (t) => {
  const { page, screen } = await overFile(t, (result) => {
    const row = result.rules.rows[0];
    result.rules.rows = Array.from({ length: 25 }, (_, i) => like(row, { id: `n_rule_${pad3(i)}`, key: `RULE-${pad3(i)}` }));
    result.rules.total = 25;
    result.rules.summary.rules = 25;
  });
  assert.equal(screen.querySelectorAll('.fx-frule').length, values.rulesMax);
  assert.equal(screen.querySelector('.fx-fgroup[data-key=rules] [data-act=fmore]').textContent, G.more(25 - values.rulesMax));
  overCap(page);
});

test('a rule of a file\'s path names 3 of the globs that put the file in its scope whatever the answer carries, and the rest as +N', async (t) => {
  const { page, screen } = await overFile(t, (result) => { result.rules.rows[0].scope = { matched: ['a/**', 'b/**', 'c/**', 'd/**', 'e/**'], matchedTotal: 6 }; });
  const why = screen.querySelector('.fx-frule .fx-bwhy');
  assert.deepEqual(texts(why.querySelectorAll('code')).filter((text) => text.endsWith('/**')), ['a/**', 'b/**', 'c/**'].slice(0, values.matchedMax));
  assert.ok(why.textContent.includes(` ${L.whyMore.more(6 - values.matchedMax)}`));
  overCap(page);
});

// The largest answers the contract allows: every list at its cap, the counts adding up. A row is every list
// item and table row of the screen (the path is in the bar, as on the page), a line a group's static line; a
// screen of the tab draws at most focusRows rows and groupsMax lines (docs/gui.md: 170 and 20).
const drawn = (page) => ({ rows: page.all('li').length + page.all('tbody tr').length, lines: page.all('.fx-line').length });
const within = (page, words) => {
  const { rows, lines } = drawn(page);
  assert.ok(rows <= SOURCE.values.focusRows, `${words}: ${rows} rows`);
  assert.ok(lines <= SOURCE.values.groupsMax, `${words}: ${lines} lines`);
  return rows;
};

test('the Rule scope at its largest draws at most 170 rows and 20 lines', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('rule', 'a rule with a file that deviates');
  const { result } = answer;
  const row = result.deviates.rows[0];
  const c = { follows: 3, deviates: 25, mixed: 1, linked: 2, unjudged: 9, boundOutsideScope: 1 };
  const judged = c.follows + c.deviates + c.mixed;
  Object.assign(result, {
    patterns: { total: 25, rows: Array.from({ length: values.patternsMax }, (_, i) => `src/p${pad3(i)}/**`) },
    issues: { total: 12, rows: Array.from({ length: values.issuesMax }, (_, i) => ({ pattern: `see ${i}`, problem: 'prose' })) },
    coverage: { inScope: judged + c.linked + c.unjudged, judged, ...c },
    deviates: { total: c.deviates, rows: Array.from({ length: values.deviatesRows }, (_, i) => like(row, { id: `a_dev_${pad3(i)}`, path: `src/api/dev${pad3(i)}.ts` })) },
    unjudged: { total: c.unjudged, folders: Array.from({ length: values.foldersMax }, (_, i) => ({ path: `src/f${i}`, files: i ? 1 : 4, rest: false })) },
  });
  page.srv.lens.rule(answer);
  await page.open(focusAddress(RULE, 'scope'));
  const box = scope(page);
  assert.equal(box.dataset.state, 'shown');
  const carried = values.patternsMax + values.issuesMax + values.deviatesRows + values.foldersMax;
  assert.equal(box.querySelectorAll('li').length, carried, 'every row the answer carries is drawn');
  within(page, 'the Rule scope');
  page.done();
});

test('the file screen at its largest draws at most 170 rows and 20 lines, also with a layer opened into a page of 50', async (t) => {
  const page = mount(t, { bar: true });
  const answer = sample('file', 'a file with units, Nodes of two layers and two rules');
  const { result } = answer;
  const node = result.groups[0].rows[0];
  const rule = result.rules.rows[0];
  result.units = { total: 25, rows: Array.from({ length: values.unitsMax }, (_, i) => `u${i}`) };
  result.groups = values.layers.map((layer) => ({ key: layer, total: 9, nodes: 9, confirmed: 9, suggested: 0, line: 'solid', relations: { implements: 9 },
    rows: Array.from({ length: values.groupRows }, (_, i) => like(node, { id: `n_${layer.toLowerCase()}_${pad3(i)}`, key: `K${layer[1]}-${pad3(i)}`, title: 't', layer, unit: null })) }));
  result.rules = { total: 25, summary: { ...result.rules.summary, rules: 25 },
    rows: Array.from({ length: values.rulesMax }, (_, i) => like(rule, { id: `n_rule_${pad3(i)}`, key: `RULE-${pad3(i)}`, title: 't' })) };
  page.srv.lens.file(answer, { L3: Array.from({ length: 60 }, (_, i) => like(node, { id: `n_page_${pad3(i)}`, key: `PG-${pad3(i)}`, layer: 'L3', unit: null })) });
  await page.open(fileAddress(result.target.id));
  const box = (key) => page.all('.fx-fgroup').find((el) => el.dataset.key === key);
  const carried = values.unitsMax + values.layers.length * values.groupRows + values.rulesMax;
  for (const layer of values.layers) assert.equal(box(layer).querySelectorAll('[data-act=frow]').length, values.groupRows, layer);
  assert.ok(within(page, 'closed') >= carried, 'every row the answer carries is drawn');
  assert.equal(drawn(page).lines, values.layers.length, 'one line a layer');
  await page.press(at(page, 'fmore', 'L3'));
  assert.equal(box('L3').querySelectorAll('[data-act=frow]').length, PAGE);
  assert.ok(within(page, 'a layer opened') >= carried - values.groupRows + PAGE);
  page.done();
});

// --- the outline of headings ------------------------------------------------------------------------------

// The headings under an element in the order a screen reader reads them: [level, text].
const outline = (el) => el.children.flatMap((child) => (/^h[1-6]$/.test(child.localName) ? [[Number(child.localName[1]), child.textContent]] : outline(child)));

test('the outline of the file screen and of the Rule scope skips no level: a layer\'s group stands under the Nodes bound', async (t) => {
  const page = mount(t);
  await page.open(fileAddress('a_cart_api'));
  const { result } = sample('file', 'a file with units, Nodes of two layers and two rules');
  assert.deepEqual(outline(page.root), [[3, result.target.path], [4, `${F.units} 2`], [4, F.bound], [5, G.layer('L4', 'API')], [5, G.layer('L6', '')], [4, `${F.rules} 2`]]);
  await page.open(focusAddress(RULE, 'scope'));
  assert.deepEqual(outline(page.root).map(([level, words]) => [level, words.replace(/ \d+$/, '')]),
    [[3, 'API modules keep to the client wrapper'], [4, R.head], [5, R.patterns], [5, R.issues], [5, R.deviates], [5, R.unjudged]]);
  page.done();
});

test('[Try again] after a page of a file\'s list that could not be turned to asks for that page, not the one on screen', async (t) => {
  const page = mount(t);
  const cut = sample('file', 'a file of a long path bound to many Nodes, cut to stay within the cap');
  const [first] = cut.result.groups[0].rows;
  const L3 = Array.from({ length: 300 }, (_, i) => like(first, { unit: i ? `u${String(i).padStart(3, '0')}` : null }));
  page.srv.lens.file(cut, { L3 });
  await page.open(fileAddress('a_wide'));
  await page.press(at(page, 'fmore', 'L3'));
  await page.press(at(page, 'fnext', 'L3'));
  page.srv.errors.set('a_wide/fileGroup', { code: 'NETWORK', message: 'no connection' });
  await page.press(at(page, 'fnext', 'L3'));
  same(page.dom.document.activeElement, at(page, 'fretry', 'L3'));
  page.srv.errors.clear();
  await page.press(at(page, 'fretry', 'L3'));
  assert.equal(page.srv.paths().at(-1), `/api/focus/file/a_wide/group?group=L3&offset=100&limit=${PAGE}`);
  const box = page.all('.fx-fgroup').find((el) => el.dataset.key === 'L3');
  assert.equal(box.querySelector('.fx-pager [role=status]').textContent, G.range(101, 150, 300));
  page.done();
});

