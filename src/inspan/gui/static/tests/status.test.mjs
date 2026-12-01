import assert from 'node:assert/strict';
import test from 'node:test';

import { PASSING_CODES, StatusMonitor, badgeState, failedState, recovered } from '../status.mjs';
import * as en from '../strings.en.mjs';
import * as ko from '../strings.ko.mjs';

test('busy from the GUI\'s own request is not shown as another Core operation writing', () => {
  assert.equal(badgeState({ state: 'busy', message: 'project store is locked' }), 'busy');
  assert.equal(badgeState({ state: 'busy', source: 'gui', message: 'the GUI is computing another request' }), 'gui_busy');
  assert.equal(badgeState({ state: 'ok' }), 'ok');
  assert.equal(badgeState({ state: 'recovery_required', source: 'gui' }), 'recovery_required');
  assert.deepEqual(['GUI_BUSY', 'STORE_BUSY', 'NETWORK', 'TIMEOUT'].map(failedState), ['gui_busy', 'busy', 'stale', 'stale']);
  for (const { S } of [en, ko]) {
    assert.ok(S.status.gui_busy && S.status.gui_busy !== S.status.busy, 'its own badge word');
    assert.ok(S.statusTitle.gui_busy && S.statusTitle.gui_busy !== S.statusTitle.busy, 'its own tooltip');
    assert.doesNotMatch(S.statusTitle.gui_busy, /CLI|AI/, 'the tooltip does not blame a CLI or AI session');
  }
});

test('the status counts as recovered only when it comes back to OK from trouble', () => {
  for (const previous of ['busy', 'gui_busy', 'recovery_required', 'stale']) assert.equal(recovered(previous, 'ok'), true, previous);
  assert.equal(recovered('ok', 'ok'), false);
  assert.equal(recovered('loading', 'ok'), false, 'the first poll is not a recovery');
  assert.equal(recovered('busy', 'recovery_required'), false);
  assert.equal(recovered('ok', 'busy'), false);
  assert.deepEqual([...PASSING_CODES].sort(), ['GUI_BUSY', 'NETWORK', 'RECOVERY_REQUIRED', 'STORE_BUSY', 'TIMEOUT']);
  assert.equal(PASSING_CODES.has('NOT_FOUND'), false, 'an error the viewer has to fix is not read again');
});

// A page double: the elements status.mjs touches and a scripted /api/status.
function fakePage(answers) {
  const el = () => ({ hidden: true, className: '', textContent: '', title: '', classList: { contains: () => false } });
  const els = { '#status-badge': el(), '#banner': el(), '#model-changed': el() };
  globalThis.document = { hidden: false, addEventListener() {}, querySelector: (selector) => els[selector] || null };
  globalThis.fetch = async () => {
    const next = answers.shift();
    if (next instanceof Error) throw next;
    return { ok: next.status === undefined || next.status < 400, status: next.status || 200, json: async () => next.body };
  };
  return { els, close() { delete globalThis.document; delete globalThis.fetch; } };
}

const ok = { body: { result: { state: 'ok', pending: [], snapshotHash: 'h1' }, gui: {} } };
const okAt = (snapshotHash) => ({ body: { result: { state: 'ok', pending: [], snapshotHash }, gui: {} } });

test('"model changed" lights when the poll or an answer of the page names another snapshot than the one the page stands on, and goes out when the page is loaded again', async () => {
  const page = fakePage([okAt('h1'), okAt('h2'), okAt('h2'), busy()]);
  try {
    const monitor = new StatusMonitor({});
    const button = page.els['#model-changed'];
    const lit = () => !button.hidden;
    monitor.saw('h1');
    assert.equal(lit(), false, 'nothing is loaded yet: there is no snapshot to differ from');
    monitor.setLoaded('h1');
    await monitor.poll();
    monitor.saw('h1');
    monitor.saw(undefined);
    assert.equal(lit(), false, 'the same snapshot, by the poll and by an answer');
    monitor.saw('h2');
    assert.equal(lit(), true, 'an answer made from another snapshot lights it without a poll');
    monitor.setLoaded('h2');
    assert.equal(lit(), false, 'the page was loaded again');
    await monitor.poll();
    assert.equal(lit(), false);
    monitor.setLoaded('h1');
    await monitor.poll();
    assert.equal(lit(), true, 'the poll lights it through the same rule');
    monitor.setLoaded('h1');
    await monitor.poll();
    assert.equal(lit(), false, 'a status that is not OK names no snapshot');
  } finally {
    page.close();
  }
});
const busy = (extra = {}) => ({ body: { result: { state: 'busy', pending: [], message: 'x', ...extra }, gui: {} } });

test('the monitor words the badge per state and reports each return to OK once', async () => {
  const page = fakePage([ok, busy({ source: 'gui' }), ok, ok, busy(), new Error('connection refused'), ok,
    { status: 423, body: { error: { code: 'GUI_BUSY', message: 'retry' } } }, ok]);
  try {
    let back = 0;
    const monitor = new StatusMonitor({ onRecovered: () => { back += 1; } });
    const badge = page.els['#status-badge'];
    await monitor.poll();
    assert.deepEqual([badge.textContent, back], [en.S.status.ok, 0], 'loading -> ok is the first read, not a recovery');
    await monitor.poll();
    assert.deepEqual([badge.textContent, badge.title, badge.className], [en.S.status.gui_busy, en.S.statusTitle.gui_busy, 'badge muted']);
    await monitor.poll();
    assert.deepEqual([badge.textContent, back], [en.S.status.ok, 1], 'gui busy -> ok');
    await monitor.poll();
    assert.equal(back, 1, 'ok -> ok');
    await monitor.poll();
    assert.deepEqual([badge.textContent, badge.title, badge.className], [en.S.status.busy, en.S.statusTitle.busy, 'badge warn']);
    await monitor.poll();
    assert.deepEqual([badge.textContent, back], [en.S.status.stale, 1], 'busy -> unreachable is still trouble');
    await monitor.poll();
    assert.equal(back, 2, 'unreachable -> ok');
    await monitor.poll();
    assert.equal(badge.textContent, en.S.status.gui_busy, 'a GUI_BUSY error answer reads the same');
    await monitor.poll();
    assert.equal(back, 3);
  } finally {
    page.close();
  }
});

test('a recovery of several items offers them as one line to copy (server order, joined with &&) before each line', async (t) => {
  const { installDom } = await import('./fake-dom.mjs');
  const dom = installDom();
  t.after(dom.remove);
  const els = Object.fromEntries(['#status-badge', '#banner', '#model-changed'].map((id) => [id, dom.el('div')]));
  dom.document.querySelector = (selector) => els[selector] || null;  // the stand-in reads no #id
  const commands = ['inspan recover er_c --project /app', 'inspan recover tx_a --project /app'];
  const answers = [{ result: { state: 'recovery_required', pending: [{ id: 'er_c', kind: 'er' }, { id: 'tx_a', kind: 'tx', status: 'prepared' }] },
    gui: { commands, all: commands.join(' && ') } },
  { result: { state: 'recovery_required', pending: [{ id: 'tx_a', kind: 'tx', status: 'prepared' }] }, gui: { commands: commands.slice(1), all: null } }];
  const before = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => answers.shift() });
  t.after(() => { globalThis.fetch = before; });
  const monitor = new StatusMonitor({});
  await monitor.poll();
  const banner = els['#banner'];
  assert.deepEqual(banner.querySelectorAll('.banner-cmds code').map((code) => code.textContent), [commands.join(' && '), ...commands]);
  assert.deepEqual(banner.querySelectorAll('.banner-cmds button').map((button) => button.textContent), [en.S.copyAll, en.S.copy, en.S.copy]);
  await monitor.poll();
  assert.deepEqual(banner.querySelectorAll('.banner-cmds code').map((code) => code.textContent), commands.slice(1), 'one line: nothing to join');
  assert.equal(ko.S.copyAll, '모두 복사');
});
