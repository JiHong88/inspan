// The Connections tab's rules, without its screen (focus.mjs): the caps the page holds whatever an answer
// carries, what an answer, a ladder, the scope of a rule and the source of a Node say (pure; nothing is counted
// here), the rows a screen draws, and the few small parts every screen of the tab draws with. focus.mjs
// re-exports what the other modules of the page and the tests import from it.
import { STATUS_MARK, edgeStatus, h, layerTextVar, layerVar, localTime } from './dom.mjs';
import { folderGroups } from './groups.mjs';
import { S } from './i18n.mjs';

export const ROWS = 6; // rows a closed group shows at most (an answer that was cut carries fewer)
export const PAGE = 50; // rows of one page of the open group
export const PAGE_FOLDERS = 6; // folder heads over one page of an open code group
export const TRAIL_MAX = 20; // steps of the path that are kept; a walk past it drops the oldest
export const CRUMBS = 5; // steps the path shows; older ones are folded into one button
// The groups of each side in the order they are drawn (the contract's): layers, then related_to on the
// left; layers, then the code relations on the right.
export const LAYERS = ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'];
export const CODE_ORDER = ['deviates', 'implements', 'verifies', 'follows', 'consumes'];
export const GROUP_ORDER = { up: [...LAYERS, 'related_to'], down: [...LAYERS, ...CODE_ORDER] };
const VERDICT = ['implements', 'verifies', 'follows', 'deviates'];
const EXPECTATIONS = ['implements', 'verifies'];
const LEFT = ['rejected', 'selfEdges', 'detached', 'brokenEdges', 'unreadableFiles'];
// The ID of a document of the ledger's index (gui_find.FILE_ID, source-contract.json `patterns.document`):
// the server's pattern of that route, which takes the `.N` a document of a split file ends in.
export const DOC_ID = /^[A-Za-z0-9_.-]{3,80}$/;
export const LIFECYCLE_MARK = { draft: '◇', review: '◈', approved: '◆', deprecated: '✕' };
// The lenses (lens-contract.json `values.lens.lenses`, and the Source lens of source-contract.json), the
// directions of a reach, the numbers of a step, and the break rows a ladder carries at most.
export const LENSES = ['connections', 'down', 'up', 'scope', 'source'];
export const DIRS = ['down', 'up'];
export const STEP_MARKS = ['confirmed', 'suggested', 'files'];
export const BREAKS_MAX = 10;
// The rows of the card's two ladders in short on the Connections lens: a row a number of a step, in each
// direction. They count in SCREEN_ROWS, and the groups keep room for them whether the ladders are drawn yet or not.
export const LADDER_ROWS = DIRS.length * STEP_MARKS.length;
// The most rows a list of rule Focus or file Focus carries (lens-contract.json `rowSteps`, first step): a
// cut with fewer rows than this shortened the lists too.
export const FOCUS_ROWS = 20;
export const STEPS = LAYERS.length; // the steps of a ladder: one a layer
export const ISSUES_MAX = 10; // what is wrong with the globs of a rule: the issues an answer carries at most
export const BINDINGS = 6; // bindings a file row shows; the rest is said as +N
export const GLOBS = 3; // globs a file row names as the ones that put it in the scope
// What the page draws of a lens answer at most, by the name lens-contract.json `values` gives each cap.
export const LENS_CAPS = { steps: STEPS, breaksMax: BREAKS_MAX, deviatesRows: FOCUS_ROWS, patternsMax: FOCUS_ROWS, issuesMax: ISSUES_MAX, foldersMax: ROWS,
  groupRows: ROWS, unitsMax: FOCUS_ROWS, rulesMax: FOCUS_ROWS, bindingsMax: BINDINGS, matchedMax: GLOBS };
// What the page draws of a source answer at most, by the name source-contract.json `values` gives each cap: 6
// rows a group, 20 document groups of the Source lens and operation groups of a ChangeSet, 12 section groups
// of an input batch.
export const SOURCE_CAPS = { groupRows: ROWS, groupsMax: 20, batchGroupsMax: 12 };
// The rows a screen of the tab draws at most, whatever list is open (docs/gui.md; source-contract.json
// `focusRows`): on the Connections screen 19 closed groups of 6 rows and a page of 50 under 6 folder heads,
// with the card's 6 ladder rows counted (the last groups then draw 6 fewer: fitRows).
export const SCREEN_ROWS = 170;
// The states of a section of the ledger (source-contract.json `sectionStates`), each with its symbol (its
// word stands beside it); the ones that leave a section open; the parts of the Source lens in their order.
export const SECTION_STATES = ['pending', 'batched', 'reflected', 'reference', 'excluded', 'deferred'];
export const SECTION_MARK = { pending: '○', batched: '◐', reflected: '●', reference: '◇', excluded: '⊘', deferred: '◷' };
export const SOURCE_PARTS = ['own', 'file', 'approximate'];

// --- what an answer says (pure; nothing is counted here) --------------------------------------------
// The verdict line: the bindings by relation and status as the server counted them, the marks it set,
// and what Core expects of the Node. A Node Core expects no code of has no expectation listed, which
// the card says in words, so that its zeros do not read as missing code.
export function verdictLine(verdict) {
  return {
    counts: VERDICT.map((relation) => ({ relation, confirmed: verdict.bindings[relation].confirmed, suggested: verdict.bindings[relation].suggested })),
    marks: [verdict.suggestedOnly ? 'suggestedOnly' : null, verdict.isolated ? 'isolated' : null, verdict.missing.length ? 'missing' : null,
      verdict.disputed ? 'disputed' : null].filter(Boolean),
    disputed: verdict.disputed || 0,
    expects: EXPECTATIONS.filter((name) => verdict.expects[name]).map((name) => ({ name, met: !verdict.missing.includes(name) })),
    conditioned: verdict.conditioned,
  };
}

// The groups of one side in the order of the contract, at most as many as that side can have. `left`
// counts the ones that are not drawn (none, unless the answer breaks the contract).
export function sideGroups(side, groups) {
  const order = GROUP_ORDER[side];
  const known = groups.filter((group) => order.includes(group.key)).sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  const drawn = known.slice(0, order.length);
  return { groups: drawn, left: groups.length - drawn.length };
}

// What a closed group shows: its first rows (Nodes) or its folder rows (code), at most ROWS (or `most`,
// fewer, while the screen has no more room: fitRows), and how many rows it leaves out: `total` minus the
// rows shown. The folder rows hold every file between them; the foot of a code group opens its files.
export function closedRows(group, most = ROWS) {
  const rows = (group.kind === 'files' ? group.folders : group.rows).slice(0, Math.max(0, Math.min(ROWS, most)));
  return { rows, more: group.kind === 'files' ? 0 : Math.max(0, group.total - rows.length) };
}

// What touches the Node and is in no group, the counts above 0 only.
export function leftOver(left) {
  return LEFT.filter((name) => left[name] > 0).map((name) => ({ name, count: left[name] }));
}

// What an answer that was cut to its size says about itself, as sentences; none when nothing was cut.
export function cutWords(cut, strings = S) {
  if (!cut) return [];
  return [cut.rows < ROWS ? strings.focus.cutRows(cut.rows) : null, cut.chars !== null ? strings.focus.cutChars(cut.chars) : null, strings.focus.cutWhole].filter(Boolean);
}

// --- what a ladder says (pure; nothing is counted here) ---------------------------------------------
// The list a number of a ladder opens (the contract's GET /api/find?kind=reach): a step's number names
// its layer, a total none; `mark` is the number's (confirmed, suggested, files) or `breaks`, and none for
// every Node reached.
export function reachQuery(id, dir, { layer = null, mark = null } = {}) {
  return { kind: 'reach', node: id, dir, ...(layer ? { layer } : {}), ...(mark ? { mark } : {}) };
}

// A reach that reaches no Node: it says so in words instead of a ladder of zeros (its files are 0 then,
// since a file is counted by the Nodes reached).
export const reachEmpty = (ladder) => ladder.total.confirmed + ladder.total.suggested === 0;

// Why a Node of a reach is a break, in words: what Core expects of it and does not find, how far it is,
// whether it is reached through confirmed Edges only, and the suggested bindings that would close it
// once confirmed (they are confirmed with the CLI: the Review tab decides Edges, never a binding). The
// review entry (suggested Edges on the way to it) is a control of its own.
export function breakWords(why, strings = S) {
  const R = strings.focus.reach;
  return [R.missing(why.missing.map((name) => R.needs[name] || name).join(', ')), R.depth(why.depth), R.basis[why.basis] || why.basis,
    why.suggestedBindings > 0 ? R.bindings(why.suggestedBindings) : null].filter(Boolean);
}

// The reach of one target, both directions, before anything of it is read.
export function newLadder(id) {
  const part = () => ({ state: 'reading', answer: null, error: null, asking: null });
  return { id, down: part(), up: part() };
}

// How a part of a ladder is drawn: 'reading', 'failed', 'empty' (it reaches no Node) or 'shown'.
export const ladderState = (part) => (part.state === 'shown' && reachEmpty(part.answer) ? 'empty' : part.state);

// --- what a rule's scope and a file say (pure; nothing is counted here) -----------------------------------
// The counts of a rule's scope as Core gives them (`inspan rules <id>`), in the order they are shown, each
// with the list it opens: the list of files of that rule (kind=files) with the judgement of the count
// (none for every file in the scope). `judged` has no list, and a count of 0 opens nothing.
export const SCOPE_COUNTS = ['inScope', 'judged', 'follows', 'deviates', 'mixed', 'linked', 'unjudged', 'boundOutsideScope'];
export const SCOPE_OPENS = { inScope: null, follows: 'follows', deviates: 'deviates', mixed: 'mixed', linked: 'linked', unjudged: 'unjudged', boundOutsideScope: 'outside' };
export function scopeCounts(id, coverage) {
  return SCOPE_COUNTS.map((name) => ({ name, n: coverage[name],
    query: Object.hasOwn(SCOPE_OPENS, name) && coverage[name] > 0 ? { kind: 'files', rule: id, ...(SCOPE_OPENS[name] ? { judgement: SCOPE_OPENS[name] } : {}) } : null }));
}

// What an answer of rule Focus or file Focus that was cut says about itself (`cut` is {rows, chars}): the
// texts were shortened, and the lists carry at most `rows` rows. The counts are always whole.
export function focusCutWords(cut, strings = S) {
  if (!cut) return [];
  return [strings.focus.cutChars(cut.chars), cut.rows < FOCUS_ROWS ? strings.focus.cutLists(cut.rows) : null, strings.focus.cutCounts].filter(Boolean);
}

// The name of a file: the last part of its path (a path that was cut keeps its end).
export const fileName = (path) => String(path || '').split('/').pop();

// The new state of a target that is read: the rule's scope of a Node, or a target that is no Node.
export const asked = (id) => ({ id, state: 'reading', answer: null, error: null, asking: null });

// --- where a Node came from and what wrote it (pure; nothing is counted here) ------------------------------
// The source of the target before anything of it is read: its answer (the card's two lines and the Source
// lens), the one group of the lens that is opened, and the number of its history, asked after that answer.
export const newSource = (id) => ({ ...asked(id), open: null, history: { state: 'waiting', total: null, error: null, asking: null } });

// The list "이력 N" stands for and opens (source-contract.json 3.3): every history entry that names the Node.
export const historyQuery = (id) => ({ kind: 'changes', node: id });

// What a source or ledger Focus answer that was cut says about itself (`cut` is {rows, chars}; `chars` null when no text was
// cut): the texts were shortened, and each list carries at most `rows` rows when that is fewer than a group
// shows. The counts are whole. (ChangeSet Focus puts the words of its `cut.groups` before these.)
export function ledgerCutWords(cut, strings = S) {
  if (!cut) return [];
  return [cut.chars === null ? null : strings.focus.cutChars(cut.chars), cut.rows < ROWS ? strings.focus.cutLists(cut.rows) : null, strings.focus.cutCounts].filter(Boolean);
}

// A recorded approval in words: who, how and when it was approved, that it was not required, or its status.
// `approved`: the words of an approval given (the card's line by default; ChangeSet Focus names it under its
// own label "Approval", so its words do not say "approved" again).
export function approvalWords(approval, strings = S, time = localTime, approved = strings.focus.approval.approved) {
  const A = strings.focus.approval;
  if (!approval) return A.none;
  if (approval.status === 'approved') {
    return approved(approval.approvedBy, approval.approvedVia === null ? null : A.via[approval.approvedVia] || approval.approvedVia, approval.approvedAt ? time(approval.approvedAt) : null);
  }
  return A.status[approval.status] || approval.status;
}

// Where an operation's target of ChangeSet Focus leads: a Node opens itself and an Edge its `from` Node (both
// with the entry `change`), a file its screen; a target the model does not have now leads nowhere.
export function operationTarget(row) {
  if (row.node) return { kind: 'node', node: { id: row.id, key: row.node.key, title: row.node.title, layer: row.node.layer } };
  if (row.edge) return { kind: 'node', node: { id: row.edge.from.id, key: row.edge.from.key, title: null, layer: row.edge.from.layer } };
  if (row.file) return { kind: 'file', id: row.id };
  return null;
}

// The document groups of the Source lens in the order they are drawn (the Node's own citations, then those
// through a file, then the approximate part), at most `most` groups in all whatever the answer carries; each
// part with the groups it has left out (its documents less the groups drawn).
export function lensParts(lens, most = SOURCE_CAPS.groupsMax) {
  let left = most;
  return SOURCE_PARTS.filter((name) => lens[name]).map((name) => {
    const part = lens[name];
    const groups = part.groups.slice(0, Math.max(0, left));
    left -= groups.length;
    return { name, part, groups, line: name === 'approximate' ? 'dashed' : 'solid', leftOut: Math.max(0, part.documents - groups.length) };
  });
}

export function groupName(group, layerNames = {}, strings = S) {
  if (group.kind === 'files') return strings.focus.group.code(group.key);
  return group.key === 'related_to' ? strings.focus.group.related : strings.focus.group.layer(group.key, layerNames[group.key] || '');
}

// The rows each closed list of a screen draws while one list of it is open into a page, so that the screen
// draws SCREEN_ROWS rows at most (ChangeSet Focus and the Source lens have lists beside their 20 groups, the
// Connections lens the card's ladder rows beside its 20 groups and a code page's folder heads).
// `lists` are the screen's lists that open into pages, in the order they are drawn, as [key, the rows it
// draws closed]; `open` is the slot's open list; `fixed` are the rows of the lists that open into no page,
// which they keep; `drawn` counts the rows the open page draws. The open page draws its rows, and the
// closed lists draw theirs in order while the screen has room: a list past that draws fewer, or none, and
// keeps its +N ▸, which opens its rows. With no page drawn every list of an answer within the contract
// draws its rows (132 at most). A Map by key.
export function fitRows(lists, open, fixed = 0, drawn = (page) => Math.min(PAGE, page.rows.length)) {
  const paged = open && open.page ? open.key : null;
  let room = SCREEN_ROWS - fixed - (paged === null ? 0 : drawn(open.page));
  return new Map(lists.map(([key, rows]) => {
    if (key === paged) return [key, rows]; // it draws its page
    const drawn = Math.max(0, Math.min(rows, room));
    room -= drawn;
    return [key, drawn];
  }));
}

// The rows of one page as they are drawn: at most PAGE; file rows under at most PAGE_FOLDERS folder heads.
// A page the server cut (`cut` not null) has paths that keep only their end ("…" and the tail): split into
// folders they would name a "…" folder and put files that differ only in their start under one name, so its
// rows are drawn flat, each with the path the server sent, under no head (one group, `flat`).
export function pageRows(page) {
  if (page.kind !== 'files') return { rows: page.rows.slice(0, PAGE) };
  const files = page.files.slice(0, PAGE);
  if (page.cut == null) return { files: folderGroups(files, PAGE_FOLDERS) };
  return { files: files.length ? [{ path: '', files: new Set(files.map((row) => row.path)).size, rest: false, folders: 0, flat: true, rows: files }] : [] };
}

// A folder of a page of files has a head row when it holds the rest of a folder or more than one file (fileRows);
// the rows of a cut page have none.
export const headed = (group) => !group.flat && Boolean(group.rest || group.files > 1);

// How many rows one page of a Connections group draws: its rows, and the heads over the file rows of a page of files.
export function pageDrawn(page) {
  if (page.kind !== 'files') return Math.min(PAGE, page.rows.length);
  return pageRows(page).files.reduce((sum, group) => sum + group.rows.length + (headed(group) ? 1 : 0), 0);
}

// --- small parts every screen of the tab draws with ------------------------------------------------
export const counts = (confirmed, suggested) => [h('span', { class: 'fx-n', 'aria-hidden': 'true' }, `${STATUS_MARK.confirmed}${confirmed} ${STATUS_MARK.suggested}${suggested}`),
  h('span', { class: 'sr-only' }, S.focus.counts(confirmed, suggested))];
export const statusMark = (status) => {
  const { mark, word, spoken } = edgeStatus(status);
  return [h('span', { class: 'fx-st', 'aria-hidden': 'true' }, mark), h('span', { class: spoken ? 'sr-only' : 'fx-stw' }, `${spoken ? '' : ' '}${word} `)];
};
export const layerPill = (layer) => h('span', { class: 'pill layer', style: { '--c': layerVar(layer), '--ct': layerTextVar(layer) } }, layer);
// A file's bindings as words: relation, status by symbol, the unit named, at most BINDINGS; the others as +N.
export const bindingWords = (bindings, total) => {
  const shown = bindings.slice(0, BINDINGS);
  return [shown.map((binding, at) => [at ? ', ' : null, `${S.focus.relation[binding.relation] || binding.relation} `, statusMark(binding.status),
    binding.unit !== null ? h('code', { class: 'fx-unit' }, binding.unit) : null]), total > shown.length ? ` ${S.find.list.whyMore.more(total - shown.length)}` : null];
};
