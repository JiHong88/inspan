// DOM helpers. Model text is only ever inserted as text nodes (never as HTML).
import { S, errorMessage } from './i18n.mjs';

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else if (key === 'style' && typeof value === 'object') {
      for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v);
    } else el.setAttribute(key, value === true ? '' : String(value));
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

// The Latin letter a keydown stands for, in lower case, or '' when it stands for none. The key's own
// letter when the layout gives a Latin one, so Dvorak and AZERTY keep their letters. Under a layout
// that gives another script (Hangul mode sends ㅊ, ㄱ, ㅇ for the keys C, R, D; Cyrillic с, к, в) it
// is the letter printed on that key of a US board, which `code` names (KeyC, KeyR, KeyD).
export function keyLetter(event) {
  const key = typeof event.key === 'string' ? event.key : '';
  if (/^[A-Za-z]$/.test(key)) return key.toLowerCase();
  const printed = /[\u0080-\uffff]/.test(key) ? /^Key([A-Z])$/.exec(event.code || '') : null; // not ASCII: another script
  return printed ? printed[1].toLowerCase() : '';
}

export function short(hash, n = 8) {
  return typeof hash === 'string' ? hash.slice(0, n) : '';
}

// Text in a layer color uses the palette's 4.5:1 text variant.
export function layerTextVar(layer) {
  return /^L[0-6]$/.test(layer) ? `var(--layer-${layer[1]}-text)` : 'var(--fg-2)';
}

// A layer's soft tint (badges, table heads); unknown layers fall back to the neutral second surface.
export function layerSoftVar(layer) {
  return /^L[0-6]$/.test(layer) ? `var(--layer-${layer[1]}-soft)` : 'var(--surface-2)';
}

export function layerVar(layer) {
  return /^L[0-6]$/.test(layer) ? `var(--layer-${layer[1]})` : 'var(--fg-3)';
}

export function table(headers, rows, numeric = []) {
  const head = h('tr', null, headers.map((text, i) => h('th', { class: numeric.includes(i) ? 'num' : null, scope: 'col' }, text)));
  const body = rows.map((cells) => h('tr', null, cells.map((cell, i) =>
    h('td', { class: numeric.includes(i) ? 'num' : null }, cell))));
  return h('table', null, h('thead', null, head), h('tbody', null, body));
}

export function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function localTime(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

// The trailing ` --project <path>` of each command of a line (before `&&`, `||` or the end); the path is one
// shell word as shlex.quote writes it ('…', with '"'"' for a quote inside).
const PROJECT_TAIL = / --project (?:'[^']*'|"[^"]*"|[^\s'"])+(?=$| && | \|\| )/g;

// A command as the page shows it: without its --project (every line of the page names the same project).
export function cliLabel(command) {
  return command.replace(PROJECT_TAIL, '');
}

// "The CLI command behind this value": shows the command without --project, copies it whole.
export function cliButton(command, onCopied) {
  return h('button', { type: 'button', class: 'cli', title: `${S.cliTitle}\n${command}`, onclick: async () => {
    if (await copyText(command) && onCopied) onCopied(S.copied);
  } }, cliLabel(command));
}

// The line that starts this server again with a ledger (gui_source.unavailable: its own port, folders and
// --read-only): copied whole, and said, after it, to run once this server is stopped (its port is in use until then).
// A line without the <ledger> placeholder is one `inspan gui` finds the newest ledger and its index by itself for.
export function restartButton(command, onCopied) {
  const note = command.includes('<ledger>') ? S.restartFirst : S.restartFound;
  return h('span', { class: 'restart' }, cliButton(command, onCopied), ' ', h('span', { class: 'note' }, note));
}

// A titled card; `sub` is a muted subtitle line, `command` adds the copyable CLI command.
export function card({ title, sub, command, span, onCopied }, ...body) {
  return h('section', { class: span ? `card ${span}` : 'card' },
    h('h4', null, h('span', null, title), sub ? h('span', { class: 'sub' }, sub) : null,
      command ? cliButton(command, onCopied) : null),
    h('div', { class: 'body' }, body));
}

// The two lines of an error box: the message of the UI language for the code (Core's own text when
// the code has none) and, under it, Core's text only when it adds something to the headline.
export function errorLines(error) {
  const headline = errorMessage(error.code, error.message);
  const raw = error.message || '';
  return { headline, code: error.code || '', detail: raw && raw !== headline ? raw : '' };
}

// `data-code` lets the page find the panes that failed for a passing reason (status.mjs).
export function errorBox(error) {
  const { headline, code, detail } = errorLines(error);
  return h('div', { class: 'error', role: 'alert', dataset: { code } }, headline,
    h('div', { class: 'note' }, h('code', null, code), detail ? ` ${detail}` : null));
}

// The status of an Edge (or of a binding) by symbol and by word, never by colour (docs/gui.md): the page's one table,
// read by the search's rows, the status marks of Focus and of the lists. ● and ◌ are the everyday marks: their word
// is for a screen reader (`spoken`). A rejected Edge has its own mark, and its word is shown beside it too. A status
// this build does not know shows '?' and its own text.
export const STATUS_MARK = { confirmed: '●', suggested: '◌', rejected: '✕' };
export function edgeStatus(status) {
  return { mark: STATUS_MARK[status] || '?', word: S.edgeStatus[status] || status, spoken: status === 'confirmed' || status === 'suggested' };
}

// Which edges of a sideways-scrolling box hide content: overlay scrollbars (macOS, headless) show
// no sign of it, so the CSS fades an edge marked `more-left` / `more-right`.
export function overflowSides(scrollLeft, scrollWidth, clientWidth) {
  return { left: scrollLeft > 1, right: scrollWidth - clientWidth - scrollLeft > 1 };
}
