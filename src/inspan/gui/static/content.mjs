// Structured view of a Node's content. Built-in schemas (core.state-machine, core.acceptance-criteria,
// core.description) get their own layout; any other content is drawn from the shape of its values:
// sentences as lists, short identifiers as chips, uniform objects as tables, objects as nested groups.
// Every key stays visible next to its label, and the JSON view remains one click away.
import { clear, h } from './dom.mjs';
import { S } from './i18n.mjs';

const ORDERED = new Set(['acceptanceCriteria', 'scenarios', 'steps', 'flows', 'tests']);
const IDENTIFIER = /^[A-Za-z][A-Za-z0-9_.:/{}-]*$/;
const MAX_DEPTH = 4;

const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const isScalar = (value) => value === null || ['string', 'number', 'boolean'].includes(typeof value);

// What a value looks like, which decides how it is drawn.
export function shape(value) {
  if (typeof value === 'string') return value.length > 80 ? 'text' : 'scalar';
  if (isScalar(value)) return 'scalar';
  if (Array.isArray(value)) {
    if (!value.length) return 'empty';
    if (value.every((item) => typeof item === 'string' && item.length <= 32 && IDENTIFIER.test(item))) return 'tags';
    if (value.every((item) => typeof item === 'string')) return 'list';
    // Empty objects only: items, so each shows as "none" instead of a blank table.
    if (value.every((item) => isObject(item) && Object.values(item).every(isScalar)) && value.some((item) => Object.keys(item).length)) return 'table';
    return 'items';
  }
  if (isObject(value)) return Object.keys(value).length ? 'object' : 'empty';
  return 'scalar';
}

export function isStateMachine(content) {
  return isObject(content) && Array.isArray(content.states) && content.states.every((s) => typeof s === 'string')
    && Array.isArray(content.transitions) && content.transitions.every((t) => isObject(t) && 'from' in t && 'to' in t);
}

// Rendering order: lead sentence, scalars, prose, lists, then tables and nested groups.
const RANK = { scalar: 0, text: 1, tags: 2, list: 3, empty: 4, table: 5, items: 6, object: 7 };

// Keys that read in a fixed order wherever they sit (stored content is key-sorted, which would put
// "then" before "when"): they stay together, in this order, at the place of the first of them and
// in the group of the heaviest of them (a long "given" does not fall behind a short "when").
const SEQUENCES = [['given', 'when', 'then']];

export function sortedKeys(content, skip) {
  const keys = Object.keys(content).filter((key) => !skip.has(key));
  const rank = new Map(keys.map((key) => [key, RANK[shape(content[key])]]));
  const place = new Map(keys.map((key, index) => [key, index]));
  for (const sequence of SEQUENCES) {
    const present = sequence.filter((key) => place.has(key));
    if (present.length < 2) continue;
    const first = Math.min(...present.map((key) => place.get(key)));
    const heaviest = Math.max(...present.map((key) => rank.get(key)));
    present.forEach((key, i) => { place.set(key, first + i / sequence.length); rank.set(key, heaviest); });
  }
  return keys.sort((a, b) => rank.get(a) - rank.get(b) || place.get(a) - place.get(b));
}

// Unknown ASCII keys get a readable label ("caseWorkFirstStep" -> "Case work first step"); the raw key stays
// next to it. Same rules as humanize() in view_renderer.py (tests compare both).
const HUMANIZABLE = /^[A-Za-z][A-Za-z0-9_-]*$/;

export function humanize(key) {
  if (!HUMANIZABLE.test(key)) return key;
  const text = key.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
    .split(/[_-]+| /).filter(Boolean)
    .map((w) => (w.length > 1 && w === w.toUpperCase() && w !== w.toLowerCase() ? w : w.toLowerCase())).join(' ');
  return text ? text[0].toUpperCase() + text.slice(1) : key;
}

// A known key's translation, else the humanised key; null when that only recases the key.
export function keyLabel(key, names = S.contentKeys) {
  if (Object.hasOwn(names, key)) return names[key];
  const name = humanize(key);
  return name.toLowerCase() === key.toLowerCase() ? null : name;
}

function label(key) {
  const name = keyLabel(key);
  return name ? [name, ' ', h('code', { class: 'ck' }, key)] : h('code', { class: 'ck only' }, key);
}

function scalar(value) {
  if (typeof value === 'string') return value;
  return h('code', { class: 'cv' }, value === null ? 'null' : String(value));
}

function tags(values, known) {
  return h('div', { class: 'chips' }, values.map((value) => h('span', { class: `chip${known && !known.has(value) ? ' unknown' : ''}` }, value)));
}

function list(values, ordered) {
  return h(ordered ? 'ol' : 'ul', { class: 'clist' }, values.map((value) => h('li', null, value)));
}

// Table columns: the name of each row first (step|name|title|what|label, as the business steps tab
// reads a step), then who and what (person|actor, system, result) and the ends of a transition
// (from, to), then every other key in first-seen order. Stored content is key-sorted, so the
// first-seen order alone would be alphabetical.
const LEAD = ['step', 'name', 'title', 'what', 'label', 'from', 'to', 'person', 'actor', 'role', 'system', 'result'];
export function tableColumns(values) {
  const seen = [...new Set(values.flatMap((item) => Object.keys(item)))];
  return [...LEAD.filter((key) => seen.includes(key)), ...seen.filter((key) => !LEAD.includes(key))];
}

// Ordered keys (steps, scenarios, …) number their rows like their sentence lists do.
function rows(values, ordered = false) {
  const keys = tableColumns(values);
  return h('div', { class: 'tablewrap' }, h('table', { class: 'ctable' },
    h('thead', null, h('tr', null, ordered ? h('th', { scope: 'col', class: 'num' }, '#') : null,
      keys.map((key) => h('th', { scope: 'col' }, label(key))))),
    h('tbody', null, values.map((item, i) => h('tr', null, ordered ? h('td', { class: 'num' }, String(i + 1)) : null,
      keys.map((key) => h('td', null, key in item ? scalar(item[key]) : '')))))));
}

function value(key, data, depth) {
  switch (shape(data)) {
    case 'scalar':
    case 'text':
      return h('p', { class: 'ctext' }, scalar(data));
    case 'tags':
      return tags(data);
    case 'list':
      return list(data, ORDERED.has(key));
    case 'table':
      return rows(data, ORDERED.has(key));
    case 'empty':
      return h('p', { class: 'note' }, S.none);
    case 'items':
      return h('ol', { class: 'clist items' }, data.map((item) => h('li', null, depth >= MAX_DEPTH ? json(item) : value(key, item, depth + 1))));
    default:
      return depth >= MAX_DEPTH ? json(data) : group(data, depth + 1);
  }
}

function json(data) {
  return h('pre', { class: 'json small' }, JSON.stringify(data, null, 2));
}

function scalars(content, keys) {
  if (!keys.length) return null;
  return h('dl', { class: 'kv cgrid' }, keys.flatMap((key) => [h('dt', null, label(key)), h('dd', null, scalar(content[key]))]));
}

// `folded` (top level of a folded view only): each section as a closed <details> instead of an open block.
function group(content, depth, skip = new Set(), folded = null) {
  const keys = sortedKeys(content, skip);
  const plain = keys.filter((key) => shape(content[key]) === 'scalar');
  return h('div', { class: 'cgroup' }, scalars(content, plain), keys.filter((key) => !plain.includes(key)).map((key) =>
    (folded ? folded(key, () => sectionPreview(key, content[key]), () => value(key, content[key], depth))
      : h('section', { class: 'csec' }, h('h5', null, label(key)), value(key, content[key], depth)))));
}

// --- folded view (the details panel) ------------------------------------------------------------

const PREVIEW_CHARS = 80;
const NAME_KEYS = ['step', 'name', 'title', 'what', 'label'];
const MACHINE = 'states'; // the key a folded state machine is remembered by (it also shows its transitions)

const clip = (text, n = PREVIEW_CHARS) => {
  const flat = Array.from(String(text).replace(/\s+/g, ' ').trim()); // code points: an emoji is never cut in half
  return flat.length > n ? `${flat.slice(0, n - 1).join('').trimEnd()}…` : flat.join('');
};

// What one row of a list reads as on one line: a sentence itself, a table row by its name column.
function itemText(item) {
  if (isScalar(item)) return item === null ? 'null' : String(item);
  if (!isObject(item)) return '';
  const name = [...NAME_KEYS, ...tableColumns([item])].map((key) => item[key]).find((v) => isScalar(v) && v !== null && v !== '');
  return name === undefined ? '' : String(name);
}

// The closed line of a folded section: how many entries it holds (null for prose) and its first words.
export function sectionPreview(key, data) {
  switch (shape(data)) {
    case 'scalar':
    case 'text':
      return { count: null, preview: clip(data === null ? 'null' : data) };
    case 'empty':
      return { count: 0, preview: '' };
    case 'object': {
      const keys = Object.keys(data);
      return { count: keys.length, preview: clip(keys.slice(0, 3).map((k) => keyLabel(k) || k).join(', ')) };
    }
    default:
      return { count: data.length, preview: clip(itemText(data[0])) };
  }
}

// The sections a folded view folds, in drawing order: the state machine first, then every key that is not a scalar.
export function foldKeys(content) {
  if (!isObject(content)) return [];
  const skip = new Set(typeof content.description === 'string' ? ['description'] : []);
  if (Array.isArray(content[CONFLICTS]) && content[CONFLICTS].length) skip.add(CONFLICTS); // drawn as its own block
  const machine = isStateMachine(content);
  if (machine) ['states', 'transitions'].forEach((key) => skip.add(key));
  return [...(machine ? [MACHINE] : []), ...sortedKeys(content, skip).filter((key) => shape(content[key]) !== 'scalar')];
}

// Opened at first: nothing, unless there is a single section (then folding it only costs a click).
export function foldDefault(content) {
  const keys = foldKeys(content);
  return new Set(keys.length <= 1 ? keys : []);
}

// <details> whose body is drawn when first opened. `open` is read, `onToggle(key, open)` told of each change.
function foldSection(key, head, body, open, onToggle) {
  const inside = h('div', { class: 'cfbody' });
  const el = h('details', { class: 'csec fold', 'data-key': key }, h('summary', null, head), inside);
  const fill = () => { if (el.open && !inside.childElementCount) clear(inside, body()); };
  el.addEventListener('toggle', () => {
    fill();
    if (onToggle) onToggle(key, Boolean(el.open));
  });
  if (open.has(key)) {
    el.open = true;
    fill();
  }
  return el;
}

function foldHead(key, { count, preview }) {
  return [h('span', { class: 'flabel' }, label(key)), count === null ? null : h('span', { class: 'count' }, String(count)),
    preview ? h('span', { class: 'fprev' }, preview) : null];
}

// Transitions grouped by their start state: "todo → in_progress, on_hold, done". A condition shared
// by a whole group is shown once; differing conditions stay next to their target.
export function groupTransitions(transitions) {
  const groups = new Map();
  for (const t of transitions) {
    if (!groups.has(t.from)) groups.set(t.from, []);
    groups.get(t.from).push(t);
  }
  return [...groups].map(([from, items]) => {
    const details = items.map((t) => Object.fromEntries(Object.entries(t).filter(([key]) => key !== 'from' && key !== 'to')));
    const same = details.every((d) => JSON.stringify(d) === JSON.stringify(details[0]));
    return { from, targets: items.map((t, i) => ({ to: t.to, detail: same ? null : details[i] })), shared: same ? details[0] : null };
  });
}

function stateMachine(content) {
  const states = new Set(content.states);
  const chip = (state) => h('span', { class: `chip${states.has(state) ? '' : ' unknown'}`, title: states.has(state) ? null : S.unknownState }, String(state));
  const detail = (d) => (d && Object.keys(d).length ? h('span', { class: 'cond' }, Object.entries(d).map(([key, v], i) =>
    [i ? ' · ' : '', key === 'condition' ? '' : `${key}: `, scalar(v)])) : null);
  const groups = groupTransitions(content.transitions);
  return h('section', { class: 'csec machine' },
    h('h5', null, label('states')), tags(content.states),
    h('h5', null, label('transitions'), h('span', { class: 'count' }, String(content.transitions.length))),
    groups.length ? h('ul', { class: 'transitions' }, groups.map((g) => h('li', null,
      h('span', { class: 'edge' }, chip(g.from), h('span', { class: 'arrow', 'aria-hidden': 'true' }, '→'),
        g.targets.map((t) => h('span', { class: 'target' }, chip(t.to), detail(t.detail)))),
      detail(g.shared))))
      : h('p', { class: 'note' }, S.none));
}

// --- conflict records (content.x-conflicts) ----------------------------------------------------
// The reserved annotation key of Core's conflict_record: each entry is one contradiction between sources. Open
// entries are drawn above the content as the "Disputed" block (topic, disputed field, each reading with its sources,
// the one the content holds now), resolved ones folded and greyed, and entries of another shape counted. A value that
// is not a list stays where the other keys are.
export const CONFLICTS = 'x-conflicts';

// Which entry is open, resolved or malformed is Core's reading (conflict_record.read_conflicts: ENTRY_SCHEMA and
// its own rules), so this view agrees with Focus, Find, open-items and the CLI notice. The page draws stored content
// as it comes, so the rules are written here once more; tests/conflict-cases.json holds Core and this to the same
// answers.
const CONFLICT_ID = /^cf_[A-Za-z0-9_-]{1,64}$/;
const CONFLICT_NODE = /^n_[A-Za-z0-9_-]{3,64}$/;
const PLACEHOLDERS = ['<the decision>', '<where the person decided>', '<index of the chosen reading>', '<the decided value>'];
const only = (object, keys) => Object.keys(object).every((key) => keys.includes(key));
const boundedText = (v, most) => typeof v === 'string' && [...v].length >= 1 && [...v].length <= most && /\S/.test(v);
const listOf = (v, least, most, ok) => Array.isArray(v) && v.length >= least && v.length <= most && v.every(ok);
const sourceList = (v) => listOf(v, 1, 20, (source) => boundedText(source, 500));

function disputedPathProblem(path) {
  if (typeof path !== 'string' || !path.startsWith('/content/') || /~(?![01])/.test(path)) return true;
  const tokens = path.split('/').slice(1).map((token) => token.replaceAll('~1', '/').replaceAll('~0', '~'));
  return !tokens[1] || tokens[1].startsWith('x-');
}

function wellFormed(entry) {
  if (!isObject(entry) || !only(entry, ['id', 'status', 'topic', 'path', 'readings', 'nodeIds', 'resolution'])) return false;
  if (typeof entry.id !== 'string' || !CONFLICT_ID.test(entry.id) || !['open', 'resolved'].includes(entry.status) || !boundedText(entry.topic, 200)) return false;
  const reading = (r) => isObject(r) && only(r, ['text', 'sources', 'inContent']) && boundedText(r.text, 2000) && sourceList(r.sources)
    && (r.inContent === undefined || typeof r.inContent === 'boolean');
  if (!listOf(entry.readings, 2, 10, reading) || entry.readings.filter((r) => r.inContent === true).length > 1) return false;
  if ('path' in entry && disputedPathProblem(entry.path)) return false;
  if ('nodeIds' in entry && !(listOf(entry.nodeIds, 1, 20, (id) => typeof id === 'string' && CONFLICT_NODE.test(id))
    && new Set(entry.nodeIds).size === entry.nodeIds.length)) return false;
  if ((entry.status === 'resolved') !== ('resolution' in entry)) return false; // resolved needs it, open refuses it
  const { resolution } = entry;
  if (resolution === undefined) return true;
  if (!isObject(resolution) || !only(resolution, ['text', 'sources', 'reading']) || !boundedText(resolution.text, 2000) || !sourceList(resolution.sources)) return false;
  if ('reading' in resolution && !(Number.isInteger(resolution.reading) && resolution.reading >= 0 && resolution.reading < Math.min(10, entry.readings.length))) return false;
  return ![resolution.text, ...resolution.sources].some((v) => PLACEHOLDERS.includes(v.trim().toLowerCase()));
}

// The state of each entry by index: open, resolved or malformed (an ID an earlier entry holds is malformed too).
export function conflictStates(value) {
  const seen = new Set();
  return (Array.isArray(value) ? value : []).map((entry) => {
    const id = isObject(entry) && typeof entry.id === 'string' ? entry.id : null;
    const state = wellFormed(entry) && !seen.has(id) ? entry.status : 'malformed';
    seen.add(id);
    return state;
  });
}

export function conflictParts(value) {
  const items = Array.isArray(value) ? value : [];
  const states = conflictStates(items);
  return { open: items.filter((_, i) => states[i] === 'open'), resolved: items.filter((_, i) => states[i] === 'resolved'),
    malformed: states.filter((state) => state === 'malformed').length };
}

function conflictEntry(entry) {
  const C = S.conflicts;
  const sources = (list) => (Array.isArray(list) && list.length ? h('span', { class: 'chips' }, list.map((source) => h('span', { class: 'chip' }, String(source)))) : null);
  return h('div', { class: 'cconflict', dataset: { id: String(entry.id || '') } },
    h('p', null, h('span', { class: 'ctopic' }, entry.topic), entry.id ? [' ', h('code', null, String(entry.id))] : null,
      typeof entry.path === 'string' ? [' · ', C.path, ' ', h('code', { class: 'cpath' }, entry.path)] : null),
    entry.readings.map((item) => h('p', { class: `creading${item.inContent ? ' here' : ''}` }, String(item.text ?? ''), ' ',
      sources(item.sources), item.inContent ? h('span', { class: 'chere' }, C.inContent) : null)),
    Array.isArray(entry.nodeIds) && entry.nodeIds.length ? h('p', { class: 'note' }, C.involves, ' ', entry.nodeIds.map((id, i) => [i ? ', ' : '', h('code', null, String(id))])) : null,
    isObject(entry.resolution) ? h('p', { class: 'note' }, C.decided, ' ', String(entry.resolution.text ?? ''), ' ', sources(entry.resolution.sources)) : null);
}

// null when the value holds no entry worth a block (then the key is drawn as any other).
export function conflictBlock(value) {
  if (!Array.isArray(value) || !value.length) return null;
  const C = S.conflicts;
  const { open, resolved, malformed } = conflictParts(value);
  return h('section', { class: 'cconflicts', role: 'note', dataset: { open: String(open.length) } },
    open.length ? [h('h5', null, C.title(open.length)), h('p', { class: 'note' }, C.lead), open.map(conflictEntry)] : null,
    resolved.length ? h('details', { class: 'cresolved' }, h('summary', null, C.resolved(resolved.length)), resolved.map(conflictEntry)) : null,
    malformed ? h('p', { class: 'note cmalformed' }, C.malformed(malformed)) : null);
}

// The structured view of one content object. Folded (the details panel): the description and the
// scalar values stay open as the summary; every other section, the state machine as "states N ·
// transitions M", is a <details> drawn when first opened. `open` (a Set of keys, foldDefault() when
// null) says which start open; `onToggle(key, open)` is told when the reader opens or closes one.
export function renderContent(content, { fold = false, open = null, onToggle = null } = {}) {
  if (!isObject(content)) return value('', content, 0);
  const opened = fold ? open || foldDefault(content) : null;
  const folded = fold ? (key, preview, body) => foldSection(key, foldHead(key, preview()), body, opened, onToggle) : null;
  const skip = new Set();
  const parts = [];
  const disputed = conflictBlock(content[CONFLICTS]);
  if (disputed) {
    skip.add(CONFLICTS);
    parts.push(disputed); // first: nobody reads the content below as decided before seeing it
  }
  if (typeof content.description === 'string') {
    skip.add('description');
    parts.push(h('p', { class: 'lead' }, content.description));
  }
  if (isStateMachine(content)) {
    skip.add('states');
    skip.add('transitions');
    parts.push(fold ? foldSection(MACHINE, h('span', { class: 'flabel' }, S.fold.machine(content.states.length, content.transitions.length)),
      () => stateMachine(content), opened, onToggle) : stateMachine(content));
  }
  parts.push(group(content, 0, skip, folded));
  return h('div', { class: `structured${fold ? ' folded' : ''}` }, parts);
}
