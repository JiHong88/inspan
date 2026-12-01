// Status badge and banner: polls /api/status every 10 s while the tab is visible.
// A new snapshotHash never reloads by itself; it lights the "model changed" button. So does an answer
// of the page that names another snapshot than the one the page stands on (`saw`): the page need not
// wait for the next poll to say that what it shows is of a model that has changed.
// When the status returns to OK after busy, recovery or no connection, `onRecovered` lets the
// page read again the panes that failed meanwhile (their snapshot did not change).
import { api } from './api.mjs';
import { $, clear, copyText, h } from './dom.mjs';
import { S } from './i18n.mjs';

export const POLL_MS = 10000;
const BADGE = { ok: 'ok', busy: 'warn', gui_busy: 'muted', recovery_required: 'err', stale: 'muted', loading: 'muted' };

// The badge state for one /api/status result. The server answers `busy` in two cases: another
// Core operation holds the project lock, or (source `gui`) this GUI is still computing an earlier
// request of its own. The second is not somebody else writing, so it has its own words.
export function badgeState(result) {
  return result.state === 'busy' && result.source === 'gui' ? 'gui_busy' : result.state;
}

// The same for a status request that failed.
export function failedState(code) {
  return code === 'GUI_BUSY' ? 'gui_busy' : code === 'STORE_BUSY' ? 'busy' : 'stale';
}

// Error codes that pass without the viewer doing anything in the GUI: a pane that failed with
// one of them is worth reading again once the status is OK.
export const PASSING_CODES = new Set(['STORE_BUSY', 'GUI_BUSY', 'RECOVERY_REQUIRED', 'NETWORK', 'TIMEOUT']);
const TROUBLED = new Set(['busy', 'gui_busy', 'recovery_required', 'stale']);

// Whether the status just came back: OK now, and busy, under recovery or unreachable before.
export function recovered(previous, next) {
  return next === 'ok' && TROUBLED.has(previous);
}

export class StatusMonitor {
  constructor({ onRecovery, onRecovered, toast }) {
    this.onRecovery = onRecovery || (() => {});
    this.onRecovered = onRecovered || (() => {});
    this.toast = toast;
    this.loadedHash = null;
    this.state = 'loading';
    this.timer = null;
    document.addEventListener('visibilitychange', () => (document.hidden ? this.stop() : this.start(true)));
  }

  setLoaded(hash) {
    this.loadedHash = hash;
    $('#model-changed').hidden = true;
  }

  // The server answered from the snapshot `hash` (the status poll, an answer of Home or of a list): when
  // it is not the one the page stands on, "model changed" lights. Nothing is read again by itself.
  saw(hash) {
    if (this.loadedHash && hash && hash !== this.loadedHash) $('#model-changed').hidden = false;
  }

  start(now = false) {
    this.stop();
    if (now) this.poll();
    this.timer = setInterval(() => this.poll(), POLL_MS);
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
  }

  render(state) {
    this.state = state;
    const badge = $('#status-badge');
    badge.className = `badge ${BADGE[state] || 'muted'}`;
    badge.textContent = S.status[state] || state;
    badge.title = S.statusTitle[state] || '';
  }

  async poll() {
    if (this.inflight) return; // a slow answer must not stack polls
    this.inflight = true;
    const before = this.state;
    let payload;
    try {
      payload = await api('/api/status', { retry: false });
    } catch (error) {
      this.render(failedState(error.code));
      return;
    } finally {
      this.inflight = false;
    }
    const result = payload.result;
    this.render(badgeState(result));
    const banner = $('#banner');
    if (result.state === 'recovery_required') {
      const commands = (payload.gui && payload.gui.commands) || [];
      const all = payload.gui && typeof payload.gui.all === 'string' && payload.gui.all ? payload.gui.all : null;
      const line = (cmd, label) => h('div', { class: 'cmd' }, h('code', null, cmd),
        h('button', { type: 'button', class: 'ghost small', onclick: async () => {
          if (await copyText(cmd)) this.toast(S.copied);
        } }, label));
      clear(banner,
        h('div', { class: 'banner-text' },
          h('strong', null, S.status.recovery_required), ' — ', S.recoveryBanner,
          h('ul', { class: 'pending' }, result.pending.map((item) =>
            h('li', null, h('code', null, item.id || item.kind), item.status ? ` ${item.status}` : '',
              item.changeSetId ? h('span', { class: 'hash' }, ` ${item.changeSetId}`) : '',
              item.message ? ` ${item.message}` : '')))),
        // Several lines: first all of them as one (server order, joined with &&), then each on its own.
        h('div', { class: 'banner-cmds' }, all ? line(all, S.copyAll) : null, commands.map((cmd) => line(cmd, S.copy))));
      banner.className = 'banner err';
      banner.hidden = false;
      this.onRecovery(true);
      return;
    }
    if (!banner.hidden && banner.classList.contains('err')) {
      banner.hidden = true;
      this.onRecovery(false);
    }
    if (result.state === 'ok') this.saw(result.snapshotHash);
    if (recovered(before, this.state)) this.onRecovered();
  }
}
