import assert from 'node:assert/strict';
import test from 'node:test';

import { RETRY_DELAYS } from '../api.mjs';
import { DocsScreen, PREVIEW_DWELL, PREVIEW_HEADER, SOURCE_MAP, checkPreview, currencyState, defaultPath, exportCommand, folderMissing, mkdirFolder, nextOption, outPath,
  previewUrl, renamedForFormat, shellQuote, tabStop } from '../docs.mjs';
import { failedPanes } from '../wiring.mjs';
import { installDom, installFetch } from './fake-dom.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';

const report = { kind: 'report', id: 'design-status' };
const view = { kind: 'view', id: 'v_case_overview' };
const defaults = { topImpact: 10, recentChanges: 20, diagram: 'auto', drift: true };
const project = { cliProject: '--project /app', exportRelative: 'design/docs', exportDir: '/app/design/docs' };

test('preview URLs carry the report options', () => {
  assert.equal(previewUrl(view, defaults), '/views/v_case_overview/render.html');
  assert.equal(previewUrl(report, { ...defaults, drift: false, diagram: 'summary' }),
    '/reports/design-status/render.html?topImpact=10&recent=20&diagram=summary&drift=false');
});

test('the shown command writes the same file the save button writes', () => {
  assert.equal(exportCommand(report, defaults, 'html', project, 'status.html'),
    'inspan report design-status --format html --top-impact 10 --recent 20 --project /app --out /app/design/docs/status.html');
  assert.equal(exportCommand(report, { ...defaults, diagram: 'none', drift: false }, 'markdown', project, 'a.md'),
    'inspan report design-status --format markdown --top-impact 10 --recent 20 --diagram none --no-drift --project /app --out /app/design/docs/a.md');
  assert.equal(exportCommand(view, defaults, 'markdown', project, 'v.md'),
    'inspan render v_case_overview --format markdown --project /app --out /app/design/docs/v.md');
});

test('default file names follow the document and format', () => {
  assert.equal(defaultPath(report, 'html', '2026-10-27'), 'status-2026-10-27.html');
  assert.equal(defaultPath(view, 'markdown', '2026-10-27'), 'v_case_overview-2026-10-27.md');
});

test('a Korean report keeps its language in the preview and the command', () => {
  const korean = { ...defaults, lang: 'ko' };
  assert.match(previewUrl(report, korean), /&lang=ko$/);
  assert.match(exportCommand(report, korean, 'html', project, 's.html'), / --lang ko /);
  assert.doesNotMatch(exportCommand(report, { ...defaults, lang: 'en' }, 'html', project, 's.html'), /--lang/);
});

test('the source-map report takes only the language and names the ledger and index in its command', () => {
  const source = { kind: 'report', id: SOURCE_MAP };
  const bulk = { ledgerPath: '/w/ledger.json', indexPath: '/w/index.json' };
  assert.equal(previewUrl(source, { ...defaults, lang: 'ko' }), '/reports/source-map/render.html?lang=ko');
  assert.equal(exportCommand(source, { ...defaults, lang: 'ko' }, 'markdown', project, 'map.md', bulk),
    'inspan bulk map /w/ledger.json --index /w/index.json --format markdown --lang ko --project /app --out /app/design/docs/map.md');
  assert.equal(exportCommand(source, defaults, 'html', project, 'map.html'),
    'inspan bulk map <ledger> --index <index> --format html --project /app --out /app/design/docs/map.html');
  assert.equal(defaultPath(source, 'markdown', '2026-11-02'), 'source-map-2026-11-02.md');
});

test('a Korean View keeps its language in the preview and the command', () => {
  const korean = { ...defaults, lang: 'ko' };
  assert.equal(previewUrl(view, korean), '/views/v_case_overview/render.html?lang=ko');
  assert.equal(exportCommand(view, korean, 'html', project, 'v.html'),
    'inspan render v_case_overview --format html --lang ko --project /app --out /app/design/docs/v.html');
  assert.doesNotMatch(exportCommand(view, { ...defaults, lang: 'en' }, 'html', project, 'v.html'), /--lang/);
});

test('shell words are quoted like Python shlex.quote', () => {
  assert.equal(shellQuote('status-2026-11-09.html'), 'status-2026-11-09.html');
  assert.equal(shellQuote('/w/a_b/c@d%+=:,.-x'), '/w/a_b/c@d%+=:,.-x');
  assert.equal(shellQuote(''), "''");
  assert.equal(shellQuote('my report (final).html'), "'my report (final).html'");
  assert.equal(shellQuote("it's.md"), `'it'"'"'s.md'`);
  assert.equal(shellQuote('보고서.html'), "'보고서.html'");
  assert.equal(shellQuote('a$b`c'), "'a$b`c'");
});

test('the command can be pasted from any folder: every path is quoted and --out is absolute', () => {
  assert.equal(exportCommand(view, defaults, 'html', project, 'my report (final).html'),
    "inspan render v_case_overview --format html --project /app --out '/app/design/docs/my report (final).html'");
  assert.equal(exportCommand(report, defaults, 'markdown', project, '  sub/status.md '),
    'inspan report design-status --format markdown --top-impact 10 --recent 20 --project /app --out /app/design/docs/sub/status.md');
  const spaced = { cliProject: "--project '/my app'", exportRelative: 'design/docs', exportDir: '/my app/design/docs' };
  assert.equal(exportCommand(report, defaults, 'html', spaced, 's.html'),
    "inspan report design-status --format html --top-impact 10 --recent 20 --project '/my app' --out '/my app/design/docs/s.html'");
  assert.equal(outPath({ exportDir: 'C:\\app\\design\\docs' }, 'a.html'), 'C:\\app\\design\\docs\\a.html');
  assert.equal(exportCommand(view, defaults, 'html', spaced, 'v.html', null, true),
    "mkdir -p '/my app/design/docs' && inspan render v_case_overview --format html --project '/my app' --out '/my app/design/docs/v.html'",
    'a missing folder is made first, quoted');
  assert.doesNotMatch(exportCommand(view, defaults, 'html', { ...spaced, exportDir: 'C:\\docs' }, 'v.html', null, true), /mkdir/, 'not for a Windows path');
  assert.equal(outPath({ exportDir: '/exports/' }, 'a.html'), '/exports/a.html');
  assert.equal(outPath({ exportRelative: 'design/docs' }, 'a.html'), 'design/docs/a.html', 'a server without exportDir');
});

test('the source-map command names the GUI project and quotes the ledger and index', () => {
  const source = { kind: 'report', id: SOURCE_MAP };
  const bulk = { ledgerPath: '/w dir/ledger (1).json', indexPath: '/w dir/index.json' };
  const command = exportCommand(source, defaults, 'html', project, 'map.html', bulk);
  assert.equal(command, "inspan bulk map '/w dir/ledger (1).json' --index '/w dir/index.json' --format html --project /app "
    + '--out /app/design/docs/map.html');
  assert.match(command, / --project \/app /, 'without it inspan bulk map reads the project stored in the ledger');
});

const response = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });
const busy = response(423, { error: { code: 'GUI_BUSY', message: 'another GUI request is still using the project; retry' } });

test('a preview is checked with the header that lets the server keep the render for the frame', async () => {
  const calls = [];
  const error = await checkPreview('/reports/design-status/render.html?lang=ko', {
    fetchImpl: async (url, init) => { calls.push([url, init.headers, init.credentials]); return response(200, null); } });
  assert.equal(error, null);
  assert.deepEqual(calls, [['/reports/design-status/render.html?lang=ko', { [PREVIEW_HEADER]: 'check' }, 'same-origin']]);
});

test('a busy preview is retried with the read delays and then renders', async () => {
  const answers = [busy, response(423, { error: { code: 'STORE_BUSY', message: 'writer' } }), response(200, null)];
  const waits = [];
  const heard = [];
  const error = await checkPreview('/views/v/render.html', { fetchImpl: async () => answers.shift(),
    wait: async (ms) => { waits.push(ms); }, onRetry: (attempt, waiting) => heard.push([attempt, waiting.code]) });
  assert.equal(error, null);
  assert.deepEqual(waits, RETRY_DELAYS.slice(0, 2));
  assert.deepEqual(heard, [[1, 'GUI_BUSY'], [2, 'STORE_BUSY']]);
});

test('a preview that cannot render returns its cause: at once for input errors, after the retries for busy ones', async () => {
  let calls = 0;
  const missing = response(400, { error: { code: 'INVALID_INPUT', message: 'input file not found: /w/ledger.json' } });
  assert.deepEqual(await checkPreview('/reports/source-map/render.html', { fetchImpl: async () => { calls += 1; return missing; },
    wait: async () => { throw new Error('an input error is not retried'); } }),
  { code: 'INVALID_INPUT', message: 'input file not found: /w/ledger.json' });
  assert.equal(calls, 1);
  calls = 0;
  const still = await checkPreview('/views/v/render.html', { fetchImpl: async () => { calls += 1; return busy; }, wait: async () => {} });
  assert.equal(still.code, 'GUI_BUSY');
  assert.equal(calls, RETRY_DELAYS.length + 1);
  assert.deepEqual(await checkPreview('/views/v/render.html', { fetchImpl: async () => response(502, null) }),
    { code: 'INTERNAL_ERROR', message: 'HTTP 502' });
  const offline = await checkPreview('/views/v/render.html', { fetchImpl: async () => { throw new TypeError('Failed to fetch'); } });
  assert.deepEqual(offline, { code: 'NETWORK', message: 'Failed to fetch' });
  const aborted = Object.assign(new Error('aborted'), { name: 'AbortError' });
  assert.equal((await checkPreview('/views/v/render.html', { fetchImpl: async () => { throw aborted; } })).code, 'PREVIEW_TIMEOUT');
});

test('a superseded preview check stops retrying', async () => {
  let calls = 0;
  let current = true;
  await checkPreview('/views/v/render.html', { fetchImpl: async () => { calls += 1; return busy; },
    wait: async () => { current = false; }, isCurrent: () => current });
  assert.equal(calls, 1, 'another document was picked while this one waited');
});

test('switching the format keeps a typed name and only swaps its extension', () => {
  const html = 'status-2026-11-09.html';
  const md = 'status-2026-11-09.md';
  assert.equal(renamedForFormat(html, html, md, 'markdown'), md, 'an untouched default follows the format');
  assert.equal(renamedForFormat('  ', html, md, 'markdown'), md);
  assert.equal(renamedForFormat('race-typed-by-user.html', html, md, 'markdown'), 'race-typed-by-user.md');
  assert.equal(renamedForFormat('notes/Q4.MARKDOWN', md, html, 'html'), 'notes/Q4.html');
  assert.equal(renamedForFormat('plain name', html, md, 'markdown'), 'plain name.md');
  assert.equal(renamedForFormat('v1.2 draft.htm', html, md, 'markdown'), 'v1.2 draft.md');
});

test('listbox keys move focus inside the list and every list has one tab stop', () => {
  assert.equal(nextOption('ArrowDown', 0, 3), 1);
  assert.equal(nextOption('ArrowDown', 2, 3), 2, 'no wrap at the end');
  assert.equal(nextOption('ArrowUp', 0, 3), 0);
  assert.equal(nextOption('ArrowUp', 2, 3), 1);
  assert.equal(nextOption('Home', 2, 3), 0);
  assert.equal(nextOption('End', 0, 3), 2);
  assert.equal(nextOption('Tab', 0, 3), null);
  assert.equal(nextOption('a', 1, 3), null);
  assert.equal(nextOption('ArrowDown', 0, 0), null);
  assert.equal(tabStop([false, true, false]), 1, 'the selected option');
  assert.equal(tabStop([false, false]), 0, 'a list without the selected document is still reachable');
});

test('the keys work on the drawn list: arrows move the focus and the tab stop, Enter and Space pick', async (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const screen = Object.create(DocsScreen.prototype);
  const picked = [];
  screen.select = (kind, id) => picked.push(`${kind}:${id}`);
  const list = dom.el('ul');
  list.setAttribute('role', 'listbox');
  list.append(screen.item('report', 'design-status', 'Design status', 'report'), screen.item('report', 'implementation-status', 'Implementation', 'report'),
    screen.item('view', 'v_case', 'Case overview', 'view'));
  const options = list.querySelectorAll('[role=option]');
  const stops = () => options.map((option) => option.getAttribute('tabindex'));
  const press = (index, key) => options[index].fire('keydown', { key });
  options[0].setAttribute('tabindex', '0');

  let event = await press(0, 'ArrowDown');
  assert.deepEqual([dom.document.activeElement, stops(), event.defaultPrevented], [options[1], ['-1', '0', '-1'], true], 'the next document has the focus and the tab stop');
  await press(1, 'End');
  assert.deepEqual([dom.document.activeElement, stops()], [options[2], ['-1', '-1', '0']]);
  await press(2, 'ArrowDown');
  assert.deepEqual([dom.document.activeElement, stops()], [options[2], ['-1', '-1', '0']], 'no wrap at the end');
  await press(2, 'ArrowUp');
  await press(1, 'Home');
  assert.deepEqual([dom.document.activeElement, stops()], [options[0], ['0', '-1', '-1']]);
  assert.deepEqual(picked, [], 'moving the focus renders no preview');
  event = await press(0, 'a');
  assert.equal(event.defaultPrevented, false, 'other keys are left to the browser');
  event = await press(2, 'Enter');
  await press(1, ' ');
  assert.deepEqual([picked, event.defaultPrevented], [['view:v_case', 'report:implementation-status'], true]);
  await options[0].click();
  assert.equal(picked[2], 'report:design-status');
});

test('a saved file reads as checking until its currency is known, and keeps the last state while it is checked again', () => {
  const file = { exists: true };
  assert.deepEqual(currencyState({ exists: false, current: true }), { state: 'missing', rechecking: false });
  assert.deepEqual(currencyState({ ...file, current: null, pending: true }), { state: 'checking', rechecking: false });
  assert.deepEqual(currencyState({ ...file, current: true }), { state: 'current', rechecking: false });
  assert.deepEqual(currencyState({ ...file, current: true, pending: true }), { state: 'current', rechecking: true });
  assert.deepEqual(currencyState({ ...file, current: false, pending: true }), { state: 'stale', rechecking: true });
  assert.deepEqual(currencyState({ ...file, current: null, error: 'View not found' }), { state: 'unknown', rechecking: false });
});

test('a preview that has recovered keeps no error box in the page', (t) => {
  const dom = installDom();
  t.after(dom.remove);
  const screen = Object.create(DocsScreen.prototype);
  const failed = dom.el('div');
  failed.className = 'framefail';
  failed.hidden = true;
  Object.assign(screen, { failed, frame: dom.el('iframe'), wrap: dom.el('div'), loadingNote: dom.el('div'), frameHint: dom.el('p') });
  const view = dom.el('main');
  view.append(screen.wrap, failed);
  const boxes = () => failed.querySelectorAll('.error[data-code]').map((box) => box.dataset.code);
  const tried = [];
  screen.loadPreview = (url) => tried.push(url);

  // The write lock of another process: the preview check is refused and the box says why.
  screen.preview = { url: '/render.html?id=design-status', state: 'failed', error: { code: 'STORE_BUSY', message: 'the store is busy' } };
  screen.paintPreview();
  assert.deepEqual([failed.hidden, screen.frame.hidden, boxes()], [false, true, ['STORE_BUSY']]);
  assert.deepEqual(failedPanes(view, null), [{ code: 'STORE_BUSY', inDetail: false }], 'the page reads the tab again when the status is back');
  failed.querySelector('button.retry').click();
  assert.deepEqual(tried, ['/render.html?id=design-status']);
  // The lock is gone: rendering, then shown. The box of the failure is not kept, hidden or not.
  for (const state of ['loading', 'framing', 'shown']) {
    screen.preview = { url: '/render.html?id=design-status', state };
    screen.paintPreview();
    assert.deepEqual([failed.hidden, screen.frame.hidden, boxes(), failed.childNodes.length], [true, false, [], 0], state);
    assert.deepEqual(failedPanes(view, null), [], state);
  }
  assert.equal(view.querySelectorAll('.error').length, 0, 'nothing in the tab says "failed" any more');
});

test('the command card says when the export folder is not there yet, and no longer once a save has made it', async (t) => {
  const dom = installDom();
  let exists = false;
  const net = installFetch(() => ({ result: { exportDir: '/app/design/docs', exportDirExists: exists, items: [], pending: 0,
    index: { state: 'missing' }, warnings: [] }, gui: {} }));
  t.after(() => { net.remove(); dom.remove(); });
  const screen = new DocsScreen(dom.el('div'), { project, toast() {} });
  screen.renderSave();
  const card = () => screen.save.querySelectorAll('section.card')[1];
  const note = () => card().querySelector('.cmdnote');
  assert.match(card().querySelector('pre.cmd').textContent, / --out \/app\/design\/docs\/\S+\.html$/, 'the card of the command');
  assert.equal(note().hidden, true, 'nothing is said before the server has answered');
  await screen.loadExports();
  assert.deepEqual([note().hidden, note().textContent], [false, en.S.docs.folderMissing('design/docs')],
    '`--out` does not create the folder, Save does');
  assert.match(card().querySelector('pre.cmd').textContent, /^mkdir -p \/app\/design\/docs && inspan report /, 'one line makes the folder, then writes');
  // Another document: the new form says it too, without another request.
  screen.selected = { kind: 'view', id: 'v_case_overview' };
  screen.renderSave();
  assert.equal(note().hidden, false);
  // A save made the folder; the list is read again after every save.
  exists = true;
  await screen.loadExports();
  assert.equal(note().hidden, true);
  assert.match(card().querySelector('pre.cmd').textContent, /^inspan render /, 'no mkdir once the folder is there');
  assert.deepEqual([folderMissing(null), folderMissing({}), folderMissing({ exportDirExists: true }), folderMissing({ exportDirExists: false })],
    [false, false, false, true], 'only a server that says "not there" is believed');
  for (const table of [en.S, ko.S]) {
    assert.match(table.docs.folderMissing('design/docs'), /mkdir -p/);
    // A Windows path gets no mkdir: the note says to make the folder first, not that the command does.
    assert.doesNotMatch(table.docs.folderMissing('design\\docs', false), /mkdir/);
  }
  assert.deepEqual([mkdirFolder({ exportDir: '/app/design/docs' }), mkdirFolder({ exportDir: 'C:\\app\\docs' })], ['/app/design/docs', '']);
});

// A Docs tab on a fake page whose server answers the lists at once and each render.html check from
// `checks` (a status code, 200 by default). `renders` keeps every check sent, with its headers.
function previewScreen(t, checks = []) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const dom = installDom();
  const before = globalThis.fetch;
  const renders = [];
  globalThis.fetch = async (url, init = {}) => {
    if (String(url).includes('/render.html')) {
      renders.push({ url, headers: init.headers });
      const status = checks.length ? checks.shift() : 200;
      return status === 200 ? { ok: true, status, json: async () => null, arrayBuffer: async () => new ArrayBuffer(0) }
        : response(status, { error: { code: 'GUI_BUSY', message: 'another GUI request is still using the project; retry' } });
    }
    return { ok: true, status: 200, json: async () => ({ result: { items: [], pending: 0, exportDirExists: true }, gui: {} }) };
  };
  t.after(() => { globalThis.fetch = before; dom.remove(); });
  const screen = new DocsScreen(dom.el('div'), { project, toast() {} });
  const turn = () => new Promise((resolve) => { setImmediate(resolve); });
  const tick = async (ms) => { t.mock.timers.tick(ms); for (let i = 0; i < 5; i += 1) await turn(); };
  return { screen, renders, tick };
}

test('the preview is requested only once the person has stayed on the tab', async (t) => {
  const { screen, renders, tick } = previewScreen(t);
  screen.show();
  assert.equal(screen.preview.state, 'loading', 'the rendering note shows at once');
  await tick(PREVIEW_DWELL - 1);
  assert.equal(renders.length, 0, 'passing through the tab renders nothing');
  await tick(1);
  assert.equal(renders.length, 1);
  assert.deepEqual(renders[0].headers, { [PREVIEW_HEADER]: 'check' });
  assert.equal(screen.preview.state, 'framing');
});

test('a tab left before the dwell requests nothing, and asks again when it is opened', async (t) => {
  const { screen, renders, tick } = previewScreen(t);
  screen.show();
  screen.root.hidden = true; // another tab was opened
  await tick(PREVIEW_DWELL);
  assert.deepEqual([renders.length, screen.preview.state], [0, 'idle']);
  screen.root.hidden = false;
  screen.show();
  await tick(PREVIEW_DWELL);
  assert.equal(renders.length, 1);
});

test('a busy preview stops retrying once the tab is left and leaves no error box', async (t) => {
  const { screen, renders, tick } = previewScreen(t, [423]);
  screen.show();
  await tick(PREVIEW_DWELL);
  assert.equal(renders.length, 1);
  assert.equal(screen.preview.waiting.code, 'GUI_BUSY');
  screen.root.hidden = true;
  await tick(RETRY_DELAYS[0]);
  assert.equal(renders.length, 1, 'no retry while the other tab waits on the server');
  assert.equal(screen.preview.state, 'idle');
  assert.equal(screen.root.querySelectorAll('.framefail .error').length, 0);
  screen.root.hidden = false;
  screen.show();
  await tick(PREVIEW_DWELL);
  assert.equal(renders.length, 2, 'coming back asks again');
});

test('documents picked within the dwell request only the last one', async (t) => {
  const { screen, renders, tick } = previewScreen(t);
  screen.show();
  screen.select('report', 'implementation-status');
  screen.select('view', 'v_case_overview');
  await tick(PREVIEW_DWELL);
  assert.equal(renders.length, 1);
  assert.match(renders[0].url, /^\/views\/v_case_overview\/render\.html/);
});
