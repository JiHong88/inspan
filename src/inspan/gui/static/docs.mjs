// Documents and reports: preview in a sandboxed frame, save through POST /api/export,
// and show whether each saved file is still current (.exports.json sourceHash).
import { api, query, retryDelay, shouldRetry } from './api.mjs';
import { clear, copyText, errorBox, h, localTime, short } from './dom.mjs';
import { LANG, S, errorMessage } from './i18n.mjs';

// The default file name's date is the local calendar date, like the saved times in the list (localTime).
export function localDate(date = new Date()) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}
const today = () => localDate();

// A saved file's name in the list: relative to the export folder when the server sends it
// (`name`), so a folder outside the project does not print a long absolute path.
export const exportName = (entry) => entry.name || entry.path;

export const SOURCE_MAP = 'source-map'; // the report that needs the server's --ledger/--index
export const PREVIEW_HEADER = 'X-Inspan-Preview'; // `check`: the server keeps the render for the frame that follows
export const CURRENCY_BUDGET = 1500; // ms the server may spend on sourceHash values per /api/exports request
export const PREVIEW_TIMEOUT = 120000; // ms; a report of a large model renders for many seconds behind other requests
// ms the person stays on the tab before a preview is rendered: a render holds the server's Core gate,
// so passing through the tab (or changing an option twice) does not keep the other tabs waiting.
export const PREVIEW_DWELL = 400;

export function previewUrl(selected, options) {
  if (selected.kind === 'view') return `/views/${encodeURIComponent(selected.id)}/render.html` + query({ lang: options.lang });
  if (selected.id === SOURCE_MAP) return `/reports/${SOURCE_MAP}/render.html` + query({ lang: options.lang });
  return `/reports/${encodeURIComponent(selected.id)}/render.html` + query({ topImpact: options.topImpact,
    recent: options.recentChanges, diagram: options.diagram, drift: options.drift ? 'true' : 'false', lang: options.lang });
}

// One shell word, quoted like the server's commands (Python shlex.quote), so a name with spaces or
// brackets can be pasted into a POSIX shell.
export function shellQuote(text) {
  const value = String(text);
  if (value !== '' && /^[A-Za-z0-9_@%+=:,./-]+$/.test(value)) return value;
  return `'${value.replace(/'/g, `'"'"'`)}'`;
}

// The absolute file a save writes: `inspan … --out` resolves a relative path against the shell's folder,
// so the command names the export folder in full and works from any directory.
export function outPath(project, path) {
  const folder = project.exportDir || project.exportRelative || '';
  if (!folder) return path;
  const separator = folder.includes('\\') && !folder.includes('/') ? '\\' : '/';
  return `${folder.replace(/[\\/]+$/, '')}${separator}${path}`;
}

// The CLI command that writes the same file the Save button writes. `project.cliProject` arrives quoted.
// `missing` (folderMissing): Save makes the export folder and `--out` does not, so the one line makes it first
// (`mkdir -p <folder> && `; a POSIX shell's, so not for a Windows path).
export function exportCommand(selected, options, format, project, path, bulk = null, missing = false) {
  const lang = options.lang && options.lang !== 'en' ? ['--lang', options.lang] : [];
  let parts;
  if (selected.id === SOURCE_MAP && selected.kind === 'report') {
    // --project: without it `inspan bulk map` reads the project the ledger was made for, not the one the GUI shows.
    const docs = bulk ? [shellQuote(bulk.ledgerPath), '--index', shellQuote(bulk.indexPath)] : ['<ledger>', '--index', '<index>'];
    parts = ['inspan bulk map', ...docs, '--format', format, ...lang];
  } else if (selected.kind === 'view') {
    parts = ['inspan render', shellQuote(selected.id), '--format', format, ...lang];
  } else {
    parts = ['inspan report', shellQuote(selected.id), '--format', format, '--top-impact', options.topImpact, '--recent', options.recentChanges,
      ...(options.diagram !== 'auto' ? ['--diagram', options.diagram] : []), ...(options.drift ? [] : ['--no-drift']), ...lang];
  }
  const line = [...parts, project.cliProject, '--out', shellQuote(outPath(project, String(path).trim()))].join(' ');
  const folder = mkdirFolder(project);
  return missing && folder ? `mkdir -p ${shellQuote(folder)} && ${line}` : line;
}

// The export folder a missing-folder command makes with `mkdir -p`; '' for a Windows path (no POSIX shell there).
export function mkdirFolder(project) {
  const folder = project.exportDir || project.exportRelative || '';
  return folder.includes('\\') ? '' : folder;
}

// True when the server said the export folder is not there yet (/api/exports `exportDirExists`).
// Save creates the folder, `inspan … --out` does not: until then the command starts with `mkdir -p` and the card says so. Not known
// (no answer yet, or a server that does not say) is not "missing".
export function folderMissing(exports) {
  return Boolean(exports) && exports.exportDirExists === false;
}

// The error of a preview response that is not a document (the server answers with a JSON error
// envelope), so it can be shown as an error box instead of raw JSON in the frame.
export async function previewError(response) {
  if (response.ok) return null;
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  return (payload && payload.error) || { code: 'INTERNAL_ERROR', message: `HTTP ${response.status}` };
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Whether a preview URL renders: null, or the error to show. The browser blocks an error response
// in the sandboxed frame and the page cannot look inside it, so every preview is fetched first; the
// server keeps that render for the frame (PREVIEW_HEADER), so the document is still rendered once.
// Busy codes are retried with the same delays as other reads; `onRetry` hears each wait.
export async function checkPreview(url, { fetchImpl = fetch, wait = sleep, onRetry, isCurrent = () => true, signal } = {}) {
  for (let attempt = 0; ; attempt += 1) {
    let error;
    try {
      const response = await fetchImpl(url, { credentials: 'same-origin', headers: { [PREVIEW_HEADER]: 'check' }, signal });
      error = await previewError(response);
      // Read a rendered document to its end, so the request completes instead of being cancelled half-way.
      if (!error && typeof response.arrayBuffer === 'function') await response.arrayBuffer();
    } catch (failure) {
      if (failure && failure.name === 'AbortError') return { code: 'PREVIEW_TIMEOUT', message: S.docs.previewTimeout };
      return { code: 'NETWORK', message: String(failure && failure.message ? failure.message : failure) };
    }
    if (!error || !isCurrent() || !shouldRetry('GET', error.code, attempt)) return error;
    if (onRetry) onRetry(attempt + 1, error);
    await wait(retryDelay(attempt));
    if (!isCurrent()) return error;
  }
}

export function defaultPath(selected, format, date) {
  const stem = selected.kind === 'view' ? selected.id : selected.id === SOURCE_MAP ? SOURCE_MAP : 'status';
  return `${stem}-${date}.${format === 'html' ? 'html' : 'md'}`;
}

// The file name after the format changes: the new default while the old default is untouched,
// otherwise what was typed with the new format's extension.
export function renamedForFormat(name, previousDefault, nextDefault, format) {
  const typed = String(name).trim();
  if (!typed || typed === previousDefault) return nextDefault;
  const extension = format === 'html' ? '.html' : '.md';
  const known = /\.(html?|md|markdown)$/i;
  return known.test(typed) ? typed.replace(known, extension) : typed + extension;
}

// Listbox keys (WAI-ARIA): the option index an arrow, Home or End moves focus to; null for other keys.
export function nextOption(key, index, count) {
  if (count < 1) return null;
  if (key === 'ArrowDown') return Math.min(index + 1, count - 1);
  if (key === 'ArrowUp') return Math.max(index - 1, 0);
  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;
  return null;
}

// Roving tabindex: the one option of a listbox that Tab reaches. The selected one, else the first,
// so a list without the selected document is still reachable from the keyboard.
export function tabStop(selectedFlags) {
  const selected = selectedFlags.indexOf(true);
  return selected >= 0 ? selected : 0;
}

// How one saved file's badge reads: missing | checking | current | stale | unknown, and whether
// the shown state is the last known one that the server is computing again.
export function currencyState(entry) {
  if (!entry.exists) return { state: 'missing', rechecking: false };
  if (entry.current === true) return { state: 'current', rechecking: Boolean(entry.pending) };
  if (entry.current === false) return { state: 'stale', rechecking: Boolean(entry.pending) };
  return { state: entry.pending ? 'checking' : 'unknown', rechecking: false };
}

export class DocsScreen {
  constructor(root, { project, toast }) {
    this.root = root;
    this.project = project;
    this.toast = toast;
    this.selected = { kind: 'report', id: 'design-status' };
    this.options = { topImpact: 10, recentChanges: 20, diagram: 'auto', drift: true, lang: LANG }; // documents and reports in the UI language
    this.format = 'html';
    this.loaded = false; // the lists below were requested for the model on screen
    this.views = null; // null until /api/views answers
    this.viewsError = null;
    this.brokenRefs = {}; // View id -> [{nodeId, state: broken|missing}] (gui.brokenReferences)
    this.exports = null; // null until /api/exports answers
    this.exportsError = null;
    this.bulk = null; // {ledgerPath, indexPath} when the server has a ledger: lists the source-map report
    this.preview = { url: null, state: 'idle' }; // loading | framing | shown | failed
    this.previewStale = false; // the model changed while another tab was open
    this.saveKey = null; // the document the save form was built for
    this.build();
  }

  build() {
    this.docList = h('div');
    this.savedList = h('div');
    this.frame = h('iframe', { title: S.docs.preview, sandbox: '', class: 'docframe', referrerpolicy: 'no-referrer' });
    // The server has just rendered what the frame loads (checkPreview), so a frame that stays empty
    // was blocked by the browser: a blocked sub-frame still fires `load` and a sandboxed frame cannot
    // be inspected, so the way out is on screen instead of being guessed.
    this.frame.addEventListener('load', () => this.framed());
    this.frameHint = h('p', { class: 'framehint note off' }, S.docs.blockedPreview, ' ', this.hintLink = h('a',
      { target: '_blank', rel: 'noopener noreferrer' }, S.docs.openTab));
    this.openLink = h('a', { class: 'small', target: '_blank', rel: 'noopener noreferrer' }, S.docs.openTab);
    this.previewSrc = h('strong', { class: 'src' });
    this.save = h('div', { class: 'scroll' });
    this.failed = h('div', { class: 'framefail', hidden: true });
    this.loadingNote = h('div', { class: 'frameload', role: 'status', 'aria-live': 'polite', hidden: true });
    this.wrap = h('div', { class: 'framewrap' }, this.frame, this.loadingNote, this.failed);
    clear(this.root,
      h('aside', { class: 'col left', 'aria-label': S.docs.reports }, h('div', { class: 'scroll' }, this.docList, this.savedList)),
      h('section', { class: 'col center preview' }, h('div', { class: 'previewbar' }, h('span', null, S.docs.preview, ' — '), this.previewSrc,
        h('span', { class: 'sp' }), this.openLink), this.frameHint, this.wrap),
      h('aside', { class: 'col right', 'aria-label': S.docs.save }, this.save));
  }

  // The model changed: the View list, the currency badges and the preview are read again on the next show().
  invalidate() {
    this.loaded = false;
    this.previewStale = true;
  }

  // Draws at once with what is known (the report list is fixed) and fills in the View list and the
  // saved files as their requests answer; no part waits for another. `force` reads everything again
  // and renders the preview again (the model changed); a list that failed is read again on the next visit.
  show(force = false) {
    const reading = force || !this.loaded || this.viewsError || this.exportsError ? this.load() : null;
    if (force || this.previewStale) this.preview = { url: null, state: 'idle' };
    this.previewStale = false;
    this.renderDocs();
    this.renderSaved();
    this.renderPreview();
    this.renderSave();
    return reading || Promise.resolve();
  }

  load() {
    this.loaded = true;
    const ticket = (this.loadTicket = (this.loadTicket || 0) + 1);
    const current = () => ticket === this.loadTicket;
    const views = api('/api/views').then((payload) => {
      if (!current()) return;
      this.views = payload.result;
      this.viewsError = null;
      this.brokenRefs = (payload.gui && payload.gui.brokenReferences) || {};
      this.renderDocs();
    }, (error) => {
      if (!current()) return;
      this.viewsError = error;
      this.renderDocs();
    });
    return Promise.all([views, this.loadExports()]);
  }

  // The saved files: first what the server already knows (no computing, so the list is there at once),
  // then again while values are pending; each request computes for at most CURRENCY_BUDGET ms, so
  // other requests are not kept waiting behind it.
  async loadExports() {
    const ticket = (this.exportsTicket = (this.exportsTicket || 0) + 1);
    for (let round = 0, budget = 0; ; round += 1, budget = CURRENCY_BUDGET) {
      let payload;
      try {
        payload = await api('/api/exports', { params: { budgetMs: budget } });
      } catch (error) {
        if (ticket !== this.exportsTicket) return;
        this.exportsError = error;
        this.renderSaved();
        return;
      }
      if (ticket !== this.exportsTicket) return;
      this.exports = payload.result;
      this.exportsError = null;
      this.renderSaved();
      if (this.refreshCommand) this.refreshCommand(); // the command card says whether the export folder is there
      this.setBulk((payload.gui && payload.gui.sourceMap) || null);
      // Every budgeted request computes at least one value, so this ends; the bound is a safeguard.
      if (!payload.result.pending || round > payload.result.items.length + 1) return;
    }
  }

  // The server's ledger and index ({ledgerPath, indexPath}), which list the source-map report and
  // fill its command. They are fixed while the server runs, so they are only ever learned, not unlearned.
  setBulk(bulk) {
    if (!bulk || (this.bulk && this.bulk.ledgerPath === bulk.ledgerPath && this.bulk.indexPath === bulk.indexPath)) return;
    this.bulk = bulk;
    this.renderDocs();
    if (this.refreshCommand) this.refreshCommand();
  }

  select(kind, id) {
    this.selected = { kind, id };
    this.syncSelection();
    this.renderPreview();
    this.renderSave();
  }

  isSelected(kind, id) {
    return this.selected.kind === kind && this.selected.id === id;
  }

  item(kind, id, title, sub, badge) {
    return h('li', { role: 'option', dataset: { kind, id }, 'aria-selected': 'false', tabindex: '-1',
      onclick: () => this.select(kind, id), onkeydown: (event) => this.optionKey(event, kind, id) },
    h('div', null, title, h('small', null, sub)), badge);
  }

  // Enter or Space picks the focused document; the arrow keys, Home and End move focus inside the
  // list without picking, because picking renders a preview.
  optionKey(event, kind, id) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      this.select(kind, id);
      return;
    }
    const options = [...event.currentTarget.parentElement.querySelectorAll('[role=option]')];
    const next = nextOption(event.key, options.indexOf(event.currentTarget), options.length);
    if (next === null) return;
    event.preventDefault();
    options.forEach((option, index) => option.setAttribute('tabindex', index === next ? '0' : '-1'));
    options[next].focus();
  }

  // Marks the selected option and gives each listbox one tab stop, without rebuilding the lists (focus stays).
  syncSelection() {
    for (const list of this.docList.querySelectorAll('[role=listbox]')) {
      const options = [...list.querySelectorAll('[role=option]')];
      const flags = options.map((option) => this.isSelected(option.dataset.kind, option.dataset.id));
      const focused = options.indexOf(document.activeElement);
      const stop = focused >= 0 ? focused : tabStop(flags);
      options.forEach((option, index) => {
        option.setAttribute('aria-selected', String(flags[index]));
        option.setAttribute('tabindex', index === stop ? '0' : '-1');
      });
    }
  }

  renderDocs() {
    const active = document.activeElement;
    const focused = active && this.docList.contains(active) && active.dataset.kind ? { ...active.dataset } : null;
    const views = this.views || [];
    clear(this.docList,
      h('div', { class: 'colhead' }, S.docs.reports),
      h('ul', { class: 'list doclist', role: 'listbox', 'aria-label': S.docs.reports },
        this.item('report', 'design-status', S.docs.designStatus, S.docs.designStatusSub, null),
        this.bulk ? this.item('report', SOURCE_MAP, S.docs.sourceMap, S.docs.sourceMapSub, null) : null),
      h('div', { class: 'colhead' }, S.docs.viewDocs, h('span', { class: 'sub' }, this.views ? String(views.length) : '')),
      this.viewsError ? errorBox(this.viewsError) : null,
      views.length ? h('ul', { class: 'list doclist', role: 'listbox', 'aria-label': S.docs.viewDocs },
        views.map((v) => this.item('view', v.id, v.title, `${v.id} · rev ${v.revision}`, this.brokenBadge(v.id))))
        : this.viewsError ? null : h('p', { class: 'note pad' }, this.views ? S.docs.noViews : S.docs.loadingList));
    this.syncSelection();
    if (focused) {
      const again = [...this.docList.querySelectorAll('[role=option]')]
        .find((option) => option.dataset.kind === focused.kind && option.dataset.id === focused.id);
      if (again) {
        again.focus();
        this.syncSelection();
      }
    }
  }

  renderSaved() {
    const result = this.exports;
    const items = (result && result.items) || [];
    const unreadable = Boolean(result && result.index && result.index.state === 'unreadable');
    clear(this.savedList,
      h('div', { class: 'colhead' }, S.docs.exported, h('span', { class: 'sub' }, result ? String(items.length) : '')),
      this.exportsError ? errorBox(this.exportsError) : null,
      unreadable ? h('div', { class: 'docwarn', role: 'alert' }, h('strong', null, S.docs.indexUnreadable),
        h('p', null, S.docs.indexUnreadableBody), h('code', null, result.index.path),
        h('p', { class: 'note' }, result.index.problem || '')) : null,
      items.length ? h('ul', { class: 'list doclist plainlist' }, items.map((e) => h('li', null,
        h('div', null, h('code', { title: e.path }, exportName(e)), h('small', null, `${e.id}${e.options?.lang ? ` · ${e.options.lang}` : ''} · ${localTime(e.exportedAt)} · ${short(e.sourceHash)}`)),
        this.currencyBadge(e))))
        : !result ? (this.exportsError ? null : h('p', { class: 'note pad' }, S.docs.loadingList))
          : unreadable ? null : h('p', { class: 'note pad' }, S.docs.noExports),
      h('p', { class: 'note pad' }, S.docs.currencyNote(this.project.exportRelative)));
  }

  brokenBadge(viewId) {
    const refs = this.brokenRefs[viewId];
    if (!refs || !refs.length) return null;
    return h('span', { class: 'badge plain err', title: S.docs.brokenRefsTitle(refs.length) }, S.docs.brokenRefs(refs.length));
  }

  currencyBadge(e) {
    const { state, rechecking } = currencyState(e);
    // A value the list stopped waiting for (the request failed) is unknown, not for ever "checking".
    const settled = Boolean(this.exportsError);
    if (state === 'missing') return h('span', { class: 'badge plain muted' }, S.docs.missing);
    if (state === 'checking' && !settled) return h('span', { class: 'badge plain muted' }, S.docs.checking);
    const title = rechecking && !settled ? S.docs.recheckTitle : null;
    const tone = rechecking && !settled ? ' rechecking' : '';
    if (state === 'current') return h('span', { class: `badge plain ok${tone}`, title }, S.docs.current);
    if (state === 'stale') return h('span', { class: `badge plain warn${tone}`, title: title || S.docs.staleTitle }, S.docs.stale);
    return h('span', { class: 'badge plain muted', title: e.error || '' }, S.docs.unknown);
  }

  previewUrl() {
    return previewUrl(this.selected, this.options);
  }

  // The name the list gives the selected document (its address stays in the title of the preview bar).
  selectedTitle() {
    const { kind, id } = this.selected;
    if (kind === 'view') return ((this.views || []).find((v) => v.id === id) || { title: id }).title;
    return id === SOURCE_MAP ? S.docs.sourceMap : S.docs.designStatus;
  }

  // Shows the selected document. A URL that is loading or shown is left alone; one that failed is
  // tried again, so picking the document again (or coming back to the tab) recovers once the cause is gone.
  renderPreview() {
    const url = this.previewUrl();
    this.hintLink.setAttribute('href', url);
    this.openLink.setAttribute('href', url);
    this.previewSrc.textContent = this.selectedTitle();
    this.previewSrc.title = `GET ${url}`;
    if (this.preview.url === url && this.preview.state !== 'failed') return;
    this.schedulePreview(url);
  }

  // The tab is on screen (app.mjs setView hides the others).
  isOpen() {
    return !this.root.hidden;
  }

  // The "rendering" note shows at once; the request goes out once the person has stayed PREVIEW_DWELL ms.
  // A tab left before then requests nothing, and the next show() schedules it again.
  schedulePreview(url) {
    const ticket = (this.ticket = (this.ticket || 0) + 1); // an earlier check's answer is ignored
    clearTimeout(this.dwellTimer);
    this.preview = { url, state: 'loading' };
    this.paintPreview();
    this.dwellTimer = setTimeout(() => {
      if (ticket !== this.ticket) return;
      if (!this.isOpen()) {
        this.preview = { url: null, state: 'idle' };
        this.paintPreview();
        return;
      }
      this.loadPreview(url);
    }, PREVIEW_DWELL);
  }

  // A check is not aborted when the tab is left: the server would finish the render anyway, and the
  // frame that follows is answered from it. Busy retries stop, though, and start again on the next show().
  async loadPreview(url) {
    const ticket = (this.ticket = (this.ticket || 0) + 1);
    if (this.checking) this.checking.abort(); // a superseded check; the server finishes it on its own
    const controller = (this.checking = new AbortController());
    const timer = setTimeout(() => controller.abort(), PREVIEW_TIMEOUT);
    this.preview = { url, state: 'loading' };
    this.paintPreview();
    const error = await checkPreview(url, {
      signal: controller.signal,
      isCurrent: () => ticket === this.ticket && this.isOpen(),
      onRetry: (attempt, waiting) => {
        if (ticket !== this.ticket) return;
        this.preview = { url, state: 'loading', waiting };
        this.paintPreview();
      },
    });
    clearTimeout(timer);
    if (this.checking === controller) this.checking = null;
    if (ticket !== this.ticket) return;
    if (error && !this.isOpen()) { // failed while away: no error box is left behind, and the next show() asks again
      this.preview = { url: null, state: 'idle' };
      this.paintPreview();
      return;
    }
    if (error) {
      this.preview = { url, state: 'failed', error };
      this.frame.removeAttribute('src');
    } else {
      this.preview = { url, state: 'framing' };
      this.frame.setAttribute('src', url); // answered from the render the check has just made
      setTimeout(() => { if (ticket === this.ticket) this.framed(); }, 15000); // in case no load event comes
    }
    this.paintPreview();
  }

  framed() {
    if (this.preview.state !== 'framing') return;
    this.preview = { url: this.preview.url, state: 'shown' };
    this.paintPreview();
  }

  // One of: the document, the document dimmed under a "rendering" note, or the error box with its cause.
  paintPreview() {
    const { state, error, waiting, url } = this.preview;
    const failed = state === 'failed';
    const busy = state === 'loading' || state === 'framing';
    this.failed.hidden = !failed;
    this.frame.hidden = failed;
    this.wrap.classList.toggle('loading', busy);
    this.loadingNote.hidden = !busy;
    this.frameHint.classList.toggle('off', state !== 'shown'); // the hint is true only once the server has rendered
    if (busy) {
      clear(this.loadingNote, h('div', { class: 'box' }, h('span', null, S.docs.previewLoading),
        waiting ? h('small', null, S.docs.previewWaiting(errorMessage(waiting.code, waiting.message))) : null));
    }
    // The box says why this preview failed. Once the preview is loading or shown it says nothing
    // true any more, so it is not kept in the page: an error box that stays, even hidden, reads
    // as a failed pane to whoever looks for them (the page's retry after a status recovery).
    if (failed) {
      clear(this.failed, h('p', { class: 'note strong' }, S.docs.previewFailed), errorBox(error),
        h('button', { type: 'button', class: 'retry', onclick: () => this.loadPreview(url) }, S.retry));
    } else {
      clear(this.failed);
    }
  }

  command(path) {
    return exportCommand(this.selected, this.options, this.format, this.project, path, this.bulk, folderMissing(this.exports));
  }

  defaultPath() {
    return defaultPath(this.selected, this.format, today());
  }

  // The form is built once per document: a refreshed list or a revisit keeps the typed name and the
  // last save's message.
  renderSave() {
    const key = `${this.selected.kind}:${this.selected.id}`;
    if (this.saveKey === key) {
      this.refreshCommand();
      return;
    }
    this.saveKey = key;
    const isReport = this.selected.kind === 'report';
    const isSource = isReport && this.selected.id === SOURCE_MAP; // takes only the language
    const pathInput = h('input', { type: 'text', id: 'export-path', value: this.defaultPath(), autocomplete: 'off', spellcheck: 'false' });
    const command = h('pre', { class: 'cmd' });
    const folderNote = h('p', { class: 'note cmdnote', hidden: true }, S.docs.folderMissing(this.project.exportRelative,
      Boolean(mkdirFolder(this.project))));
    const refresh = () => {
      command.textContent = this.command(pathInput.value);
      folderNote.hidden = !folderMissing(this.exports);
    };
    this.refreshCommand = refresh;
    const format = h('select', { id: 'export-format', onchange: (event) => {
      const previous = this.defaultPath();
      this.format = event.target.value;
      pathInput.value = renamedForFormat(pathInput.value, previous, this.defaultPath(), this.format);
      refresh();
    } }, h('option', { value: 'html', selected: this.format === 'html' }, S.docs.html),
    h('option', { value: 'markdown', selected: this.format === 'markdown' }, S.docs.markdown));
    pathInput.addEventListener('input', refresh);
    const number = (key, label, id) => h('label', null, label, h('input', { type: 'number', id, min: '1', max: '100', value: String(this.options[key]),
      onchange: (event) => { this.options[key] = Math.max(1, Math.min(100, Number(event.target.value) || 1)); this.renderPreview(); refresh(); } }));
    const diagram = h('select', { id: 'export-diagram', onchange: (event) => { this.options.diagram = event.target.value; this.renderPreview(); refresh(); } },
      [['auto', S.docs.diagramAuto], ['full', S.docs.diagramFull], ['summary', S.docs.diagramSummary], ['none', S.docs.diagramNone]]
        .map(([value, label]) => h('option', { value, selected: this.options.diagram === value }, label)));
    const drift = h('input', { type: 'checkbox', id: 'export-drift', checked: this.options.drift,
      onchange: (event) => { this.options.drift = event.target.checked; this.renderPreview(); refresh(); } });
    const status = h('div', { class: 'note', role: 'status', 'aria-live': 'polite' });
    const button = h('button', { type: 'submit', class: 'primary' }, S.docs.saveButton);
    const form = h('form', { class: 'saveform', onsubmit: async (event) => {
      event.preventDefault();
      button.disabled = true;
      status.textContent = S.docs.saving;
      const body = { kind: this.selected.kind, format: this.format, path: pathInput.value.trim(),
        ...(isSource ? { report: SOURCE_MAP, options: { lang: this.options.lang } }
          : isReport ? { report: this.selected.id, options: { ...this.options } } : { id: this.selected.id, options: { lang: this.options.lang } }) };
      try {
        const payload = await api('/api/export', { method: 'POST', body });
        const said = (payload.result.indexed === false ? S.docs.savedUnindexed : S.docs.saved)(payload.result.entry.path);
        status.textContent = said;
        this.toast(said, payload.result.indexed === false ? 'info' : 'ok');
      } catch (error) {
        status.textContent = `${errorMessage(error.code, '')} ${error.message}`;
      } finally {
        button.disabled = false;
      }
      this.loadExports(); // the list only: the form keeps what was typed and the message above
    } },
    h('label', null, S.docs.format, format),
    h('label', null, S.docs.path(this.project.exportRelative), pathInput),
    isReport && !isSource ? h('div', { class: 'optrow' }, number('topImpact', S.docs.topImpact, 'export-top'), number('recentChanges', S.docs.recent, 'export-recent')) : null,
    isReport && !isSource ? h('label', null, S.docs.diagram, diagram) : null,
    isReport && !isSource ? h('label', { class: 'check' }, drift, S.docs.drift) : null,
    isSource ? h('p', { class: 'note' }, S.docs.sourceMapNote) : null,
    button, status, h('p', { class: 'note' }, S.docs.saveNote));
    refresh();
    clear(this.save,
      h('div', { class: 'colhead' }, S.docs.save),
      h('section', { class: 'card' }, h('div', { class: 'body' }, form)),
      h('section', { class: 'card' }, h('h4', null, S.docs.sameCommand, h('button', { type: 'button', class: 'cli', onclick: async () => {
        if (await copyText(command.textContent)) this.toast(S.copied);
      } }, S.copy)), h('div', { class: 'body' }, command, folderNote)));
  }
}
