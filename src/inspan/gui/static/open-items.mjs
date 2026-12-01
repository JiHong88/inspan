// The open-items card, "Open items": GET /api/open-items, the answer of `inspan open-items --format json
// --project <app>` in the two groups of open_items.owner (gui_api.open_items_payload). Home draws it under its
// numbers on the Connections tab and the Overview draws it at the top of its grid: one renderer, one source.
//
// "For you" are the judgements (an impact candidate's review, a suggested Edge) of a strict approval mode and every
// open conflict between sources: each row copies its one-line command, as the server wrote it, and a conflict row
// first copies the question the person answers (which reading holds). "For the AI" is work an AI does or prepares (observations,
// implementation checks, the coverage of a managed project, a Node whose latest test run did not pass, a rule Node
// with no check or test code, a review whose files alone changed, an unreadable
// history, and the judgements of a balanced or autonomous mode, a balanced one asking first when unclear): each row
// copies a one-sentence request to paste to the host AI, in the page's language, and the group head copies one
// request for all of it. Each group draws WORK_ROWS rows at most and "All N ›" pages through the group (WORK_PAGE
// rows a page, ?who=&offset=). A category of more than FOLD_AT rows of one group (ledger questions, file
// observations, unguarded rule Nodes, suggested Edges: open_items.FOLDABLE) is one summary row the server folded (`folded`): how many, how
// they count, the command that lists them all and "All N ›", which pages through that category alone
// (?who=&category=&offset=). A ledger question row shows its state and links its batch in Focus. A category that
// was not checked is said under the groups (one that is `off`,
// `coverage` outside a managed project, has count 0 and is not); the CI gate's command closes the card. It counts
// nothing itself, opens nothing but the Review tab (a suggested Edge, when the page gives `openReview`) and
// writes nothing: a command or a request is copied, never run.
import { api, latest } from './api.mjs';
import { card, clear, cliButton, copyText, errorBox, h } from './dom.mjs';
import { S } from './i18n.mjs';

// The categories of `inspan open-items`, in its order (open_items.CATEGORIES).
export const OPEN_ITEMS = ['important', 'questions', 'estimates', 'scan', 'drafts', 'migration', 'unreviewed', 'stale', 'code', 'lag', 'docs', 'implementation', 'coverage', 'tests', 'rules', 'unguarded', 'conflicts', 'edges', 'deferred', 'pending', 'edits', 'decisions'];
// The two groups (open_items.OWNERS), in the order the card draws them.
export const OWNERS = ['human', 'ai'];
export const WORK_ROWS = 10; // rows of a group the first answer carries (gui_api.WORK_ROWS)
export const WORK_PAGE = 50; // rows of a page of one group (gui_api.WORK_PAGE)

// What a row names: the impact candidate (its Node and ChangeSet), the file, the ChangeSet, the file of a managed
// project that is not registered or not bound, its Node that has no confirmed link (and the newest ChangeSet that
// changed it), a Node that states identifiers the code dropped (and those terms), a generated document that is not the
// rendering of its View (and its state, S.find.open.docState), the Node whose latest test run did
// not pass (and that run), the file and rule check of a rule check
// hit, a rule Node nothing guards, the Edge, a prepared change nobody applied, a model file edited outside Core, an
// AI decision not yet acknowledged, or a value marked important that a session kept (the choice the person makes).
export function workTarget(row) {
  if (row.category === 'important') return row.choice; // a value marked important a session kept: the person's choice
  if (row.kind === 'inferred_question') return `${row.key || row.nodeId} · ${row.question || row.text || row.questionId}`;
  if (row.category === 'drafts') return `${row.key || row.nodeId} · ${S.find.open.draftState[row.state] || row.state} (${row.ageChangeSets ?? '?'}/${row.graceChangeSets ?? '?'})`;
  if (row.category === 'scan') return `${S.find.open.scanKind[row.kind] || row.kind} · ${row.slotId || row.path || row.batchId || row.ledgerRevisions?.join(', ') || ''}`;
  if (row.category === 'migration') return `${S.find.open.migrationKind[row.kind] || row.kind} · ${row.slot || row.slotId || row.metric || row.nodeId || ''}${row.value !== undefined ? ` ${row.value}/${row.limit}` : ''}`;
  if (row.category === 'questions') return `${row.batchId} · ${row.text}`;
  if (row.category === 'unreviewed' || row.category === 'stale') {
    if (row.state === 'unreadable') return row.changeSetId;
    return `${row.key ? `${row.key} ` : ''}${row.nodeId} · ${row.changeSetId}`;
  }
  if (row.category === 'code') return row.path;
  if (row.category === 'lag') return `${row.key ? `${row.key} ` : ''}${row.nodeId} · ${(row.terms || []).map((t) => t.term).join(', ')}`;
  if (row.category === 'docs') return `${row.path} · ${S.find.open.docState[row.state] || row.state}`;
  if (row.category === 'implementation') return row.kind ? row.path : row.changeSetId;
  if (row.category === 'coverage') {
    if (row.kind === 'unmanaged_file' || row.kind === 'unbound_file') return row.path;
    return `${row.key ? `${row.key} ` : ''}${row.nodeId}${row.changeSetId ? ` · ${row.changeSetId}` : ''}`;
  }
  if (row.category === 'tests') return `${row.key ? `${row.key} ` : ''}${row.nodeId} · ${row.runId}${row.regression ? ' · regression' : ''}`;
  if (row.category === 'rules') return `${row.path} · ${row.key || row.nodeId} ${row.checkId}`;
  if (row.category === 'unguarded') return `${row.key ? `${row.key} ` : ''}${row.nodeId} · ${row.type}`;
  if (row.category === 'conflicts') return row.state === 'malformed' ? `${row.key} · x-conflicts/${row.index ?? ''}` : `${row.key} · ${row.topic}`;
  if (row.category === 'edges') return `${row.fromKey || row.from} → ${row.toKey || row.to} · ${row.type}`;
  if (row.category === 'deferred') return `${row.changeSetId}${row.summary ? ` · ${row.summary}` : ''}`;
  if (row.category === 'pending') return `${row.path}${row.summary ? ` · ${row.summary}` : ''}`; // a prepared change nobody applied
  if (row.category === 'edits') return `${row.path}${row.key ? ` · ${row.key}` : ''}`; // a model file edited by hand
  if (row.category === 'decisions') return `${row.decisionId} · ${row.kind} · ${row.decidedBy}`; // an AI decision (read-only)
  return '';
}

// What the AI is asked to do with a row of its group (a key of S.find.open.how). A judgement is the AI's when the
// approval mode of its layer is not strict (open_items.owner): it judges the candidate or the Edge itself.
export function workHow(row) {
  // A hand edit of a generated document goes into the Nodes first, decided as the decider says.
  if (row.category === 'docs' && row.state === 'edited') return row.aiDecision ? 'carryDecide' : 'carry';
  if (row.route === 'answers' || row.kind === 'inferred_question' || row.category === 'estimates') return 'answer';
  if (row.category === 'drafts') return 'settle';
  if (row.category === 'scan') return 'scan';
  if (row.category === 'migration') return 'migration';
  if (row.aiDecision) return 'aiDecide'; // AI decision mode: the AI decides a person's item and records why
  if (row.category === 'questions') return 'relink'; // a stale copy: its batch is applied, the answer is in the Proposal
  if (row.category === 'stale' || row.category === 'unreviewed') {
    if (row.state === 'unreadable') return 'unreadable';
    return row.state === 'unreviewed' || row.state === 'stale' ? 'review' : 'recheck';
  }
  if (row.category === 'edges') return 'edge';
  if (row.category === 'rules') return 'rule'; // a rule check hit: fix the line, or propose the deviation or the check
  if (row.category === 'tests') return 'fix'; // the latest run did not pass: fix and record a passing run
  if (row.category === 'unguarded') return 'guard'; // a rule Node with no check and no test code
  if (row.category === 'lag') return 'revise'; // a Node that states names the code dropped: revise it or record why it holds
  if (row.category === 'docs') return row.state === 'invalid' || row.state === 'orphan' ? 'fixDoc' : 'render'; // render it again
  if (row.category === 'conflicts') return row.state === 'malformed' ? 'rewrite' : 'decide';
  if (row.category === 'edits') return 'repair'; // a model file edited outside Core: the person repairs it
  if (row.category === 'pending') return 'apply'; // approved, or needing no approval: the AI applies it
  if (row.kind === 'unbound_file') return 'bind'; // a registered file of a managed project that no binding links
  if (row.category === 'implementation') return !row.kind ? 'check' : row.kind === 'unregistered_change' ? 'register' : 'observe';
  if (row.category === 'coverage') return row.kind === 'unmanaged_file' ? 'register' : 'check';
  return 'observe';
}

// The one sentence a row of the AI's group copies: the command that lists it (with the project), the item, what to do.
// A judgement under a balanced approval mode (`askWhenUnclear`) also asks the AI to ask first when it is unclear.
export function askText(cli, row) {
  const O = S.find.open;
  return O.ask(cli, `${O.name[row.category] || row.category} ${workTarget(row)}`, O.how[workHow(row)] + (row.askWhenUnclear ? O.unclear : ''));
}

// The question an open conflict row copies for the person: which reading holds (open_items `conflicts`).
export function questionText(row) {
  return S.find.open.question(row.topic, row.path, (row.readings || []).map((r) => ({ text: r.text, sources: r.sources || [], inContent: r.inContent })));
}

// A button that copies a request for the host AI: it says what it copies in its title, and copies it whole.
export function askButton(text, label, onCopied, shown = S.find.open.copyAsk) {
  return h('button', { type: 'button', class: 'small ask', title: text, 'aria-label': label, onclick: async () => {
    if (await copyText(text) && onCopied) onCopied(S.copied);
  } }, shown);
}

// request: api(). onCopied(words): a command or a request was copied. openReview(): the Review tab, where a
// suggested Edge is decided (none: the row copies its command only). span: the grid class of the Overview.
// name: the request channel (each card's own, so two cards never cancel each other's read).
export class OpenItemsCard {
  constructor({ request = api, onCopied = () => {}, openReview = null, span = null, name = 'open-items' } = {}) {
    Object.assign(this, { request, onCopied, openReview, name });
    this.state = 'idle'; // 'idle' | 'reading' | 'shown' | 'failed'
    this.answer = null;
    this.error = null;
    this.asking = null; // the read that is on its way: an answer of any other read is dropped
    this.paging = null; // {who, offset, category, state: 'reading'|'shown'|'failed', answer, error}: one group (or one folded category of it) paged through
    this.box = h('div', { class: span ? `hm-open ${span}` : 'hm-open', dataset: { card: 'work' } });
    this.draw();
  }

  element() {
    return this.box;
  }

  async read() {
    const token = {};
    this.asking = token;
    this.state = 'reading';
    this.answer = null; // the items of the model before are not shown as the ones of now
    this.error = null;
    this.paging = null;
    this.draw();
    let payload;
    try {
      payload = await this.request('/api/open-items', { signal: latest(this.name) });
    } catch (error) {
      if (this.asking !== token) return;
      this.asking = null;
      this.state = error.code === 'ABORTED' ? 'idle' : 'failed';
      this.error = error;
      this.draw();
      return;
    }
    if (this.asking !== token) return;
    this.asking = null;
    this.answer = payload;
    this.state = 'shown';
    this.draw();
  }

  // Every row of one group, a page at a time ("All N ›", then the page buttons), or of one folded category of it;
  // null goes back to the first rows.
  async page(who, offset = 0, category = null) {
    if (who === null) {
      this.paging = null;
      this.draw();
      return;
    }
    const paging = { who, offset, category, state: 'reading', answer: null, error: null };
    this.paging = paging;
    this.draw();
    try {
      const params = category ? { who, category, offset } : { who, offset };
      paging.answer = await this.request('/api/open-items', { params, signal: latest(`${this.name}:page`) });
      paging.state = 'shown';
    } catch (error) {
      if (error.code === 'ABORTED') return;
      paging.state = 'failed';
      paging.error = error;
    }
    if (this.paging !== paging) return;
    this.draw();
    const head = this.box.querySelector(`[data-who="${category === 'decisions' ? 'notifications' : who}"] h5`);
    if (head) head.focus(); // the button pressed is gone with the rows it stood under
  }

  draw() {
    const O = S.find.open;
    const gui = (this.answer && this.answer.gui) || {};
    const result = this.answer && this.answer.result;
    let sub = null;
    let body = [];
    if (this.state === 'reading') body = [h('p', { class: 'note' }, O.reading)];
    else if (this.state === 'failed') body = [h('p', { class: 'note' }, O.failed), errorBox(this.error)];
    else if (this.state === 'shown' && !result) body = [h('p', { class: 'note' }, O.unavailable), gui.unavailable ? errorBox(gui.unavailable) : null];
    else if (this.state === 'shown') {
      // Only `clear` means nothing is left: a category the server did not check is said under the groups.
      const activity = result.activity || { status: result.status, total: result.counts.total };
      const unchecked = activity.notChecked || OPEN_ITEMS.filter((name) => name !== 'decisions' && result.counts[name] === null);
      sub = O.total(activity.status, activity.total, unchecked.length);
      body = [h('div', { class: 'wk-groups' }, OWNERS.map((who) => this.group(who, result, gui))),
        this.notifications(result, gui),
        unchecked.length ? h('p', { class: 'note wk-unchecked' }, O.uncheckedLine(unchecked.map((name) =>
          `${O.name[name] || name} (${(result.categories[name] && result.categories[name].reason) || '?'})`).join(' · '))) : null,
        gui.failOnAny ? h('p', { class: 'hm-open-ci note' }, O.ci, ' ', cliButton(gui.failOnAny, this.onCopied)) : null];
    }
    clear(this.box, card({ title: O.title, sub, command: gui.cli || null, onCopied: this.onCopied }, ...body));
    this.box.setAttribute('aria-busy', String(this.state === 'reading' || Boolean(this.paging && this.paging.state === 'reading')));
  }

  // One group: its name and count, its rows (the first WORK_ROWS, or the page asked for), and what moves through it.
  group(who, result, gui) {
    const O = S.find.open;
    const first = (result.work && result.work[who]) || { total: 0, offset: 0, rows: [] };
    const paged = this.paging && this.paging.who === who && this.paging.category !== 'decisions' ? this.paging : null;
    const shown = paged && paged.state === 'shown' && paged.answer.result ? paged.answer.result.work[who] : first;
    const total = shown.total;
    const cli = gui.cli || 'inspan open-items';
    const head = h('h5', { tabindex: '-1' }, O.group[who], ' ', h('b', { class: 'wk-n' }, String(total)));
    const allAsk = who === 'ai' && total ? askButton(O.askAll(cli, total), O.askAllName(total), this.onCopied, O.copyAskAll) : null;
    let rows;
    if (paged && paged.state === 'reading') rows = h('p', { class: 'note' }, O.reading);
    else if (paged && paged.state === 'failed') rows = errorBox(paged.error);
    else {
      const folded = paged ? [] : (shown.folded || []).map((fold) => this.foldRow(who, fold));
      rows = shown.rows.length || folded.length ? h('ul', { class: 'wk-list' }, folded, shown.rows.map((row) => this.row(row, cli)))
        : h('p', { class: 'note' }, O.none[who]);
    }
    return h('section', { class: 'wk-group', dataset: { who } },
      h('div', { class: 'wk-head' }, head, allAsk), h('p', { class: 'note wk-sub' }, O.groupSub[who]), rows, this.foot(who, shown, paged));
  }

  // Activity history is separate from work: routine records stay in the summary, important decisions stay visible.
  // Opening history reads the existing category page; it never acknowledges or changes any decision.
  notifications(result, gui) {
    const summary = result.notifications;
    if (!summary || summary.status === 'off') return null;
    const O = S.find.open;
    const paged = this.paging && this.paging.category === 'decisions' ? this.paging : null;
    const first = result.notificationItems || { total: 0, listed: 0, offset: 0, rows: [] };
    const shown = paged && paged.state === 'shown' && paged.answer.result ? paged.answer.result.work.human : first;
    let rows;
    if (paged && paged.state === 'reading') rows = h('p', { class: 'note' }, O.reading);
    else if (paged && paged.state === 'failed') rows = errorBox(paged.error);
    else rows = shown.rows.length ? h('ul', { class: 'wk-list' }, shown.rows.map((row) => this.row(row, gui.cli))) : null;
    const footer = paged ? this.foot('human', shown, paged)
      : summary.total ? h('p', { class: 'allrow' }, h('button', { type: 'button', class: 'link', dataset: { act: 'history' },
        onclick: () => this.page('human', 0, 'decisions') }, O.notificationHistory(summary.total))) : null;
    return h('section', { class: 'wk-notifications', dataset: { who: 'notifications' } },
      h('h5', { tabindex: '-1' }, O.notificationTitle),
      h('p', { class: 'note' }, summary.status === 'not_checked' ? O.notificationUnavailable
        : O.notificationSummary(summary.total, summary.attention, summary.routine)), rows, footer);
  }

  // "All N ›" under the first rows of a group with more; under a page, the page buttons and the way back.
  foot(who, shown, paged) {
    const O = S.find.open;
    const listed = shown.listed ?? shown.total; // the rows the pages go through: not those of a folded category
    if (!paged) {
      return listed > shown.rows.length
        ? h('p', { class: 'allrow' }, h('button', { type: 'button', class: 'link', dataset: { act: 'all' }, 'aria-label': O.allName(shown.total, O.group[who]),
          onclick: () => this.page(who, 0) }, O.all(listed)))
        : null;
    }
    const at = paged.offset;
    const to = paged.state === 'shown' ? at + shown.rows.length : at;
    const category = paged.category;
    return h('p', { class: 'allrow wk-pager' },
      paged.state === 'shown' && listed ? h('span', { class: 'note' }, O.range(at + 1, to, listed), ' ') : null,
      at > 0 ? h('button', { type: 'button', class: 'link', dataset: { act: 'prev' }, onclick: () => this.page(who, Math.max(0, at - WORK_PAGE), category) }, O.prev) : null,
      paged.state === 'shown' && to < listed ? [' ', h('button', { type: 'button', class: 'link', dataset: { act: 'next' }, onclick: () => this.page(who, to, category) }, O.next)] : null,
      ' ', h('button', { type: 'button', class: 'link', dataset: { act: 'first' }, onclick: () => this.page(null) }, O.back));
  }

  // A category the server folded (gui_api._work_group `folded`): how many and how they count (its first dimension),
  // the category's own command for all of them when it has one (else the command that lists them), and "All N ›".
  foldRow(who, fold) {
    const O = S.find.open;
    const counted = Object.entries(Object.values(fold.by || {})[0] || {}).map(([value, n]) => `${(fold.category === 'questions' && S.ov.issues.state[value]) || value} ${n}`).join(', ');
    const command = (fold.next && fold.next[0]) || fold.details;
    return h('li', { class: 'wk-row wk-fold', dataset: { category: fold.category } },
      h('span', { class: 'wk-tag' }, O.tag[fold.category] || fold.category),
      h('span', { class: 'wk-what' }, O.folded(fold.total, counted)),
      h('span', { class: 'wk-act' }, command ? cliButton(command, this.onCopied) : null, ' ',
        h('button', { type: 'button', class: 'link', dataset: { act: 'category' }, 'aria-label': O.allName(fold.total, O.name[fold.category] || fold.category),
          onclick: () => this.page(who, 0, fold.category) }, O.all(fold.total))));
  }

  // One item: what kind of work, what it names, and what the row copies (a command, or a request for the AI).
  row(row, cli) {
    const O = S.find.open;
    const target = workTarget(row);
    let act;
    if (row.category === 'conflicts' && row.state === 'open') {
      // The person decides which reading holds: the row copies the question, then the command that shows the Node.
      act = [askButton(questionText(row), `${O.copyQuestion}: ${target}`, this.onCopied, O.copyQuestion), ' ',
        row.command ? cliButton(row.command, this.onCopied) : null];
    } else if (row.category === 'docs' && row.state === 'edited' && row.command) {
      // The person's hand edit: the request that carries it into the Nodes first, then the command that overwrites it.
      act = [askButton(askText(cli, row), `${O.copyAsk}: ${O.name.docs || 'docs'} ${target}`, this.onCopied), ' ',
        cliButton(row.command, this.onCopied)];
    } else if (row.command) {
      act = [cliButton(row.command, this.onCopied),
        row.category === 'edges' && this.openReview ? [' ', h('button', { type: 'button', class: 'small', dataset: { act: 'review' }, onclick: () => this.openReview() }, O.decide)] : null];
    } else act = askButton(askText(cli, row), `${O.copyAsk}: ${O.name[row.category] || row.category} ${target}`, this.onCopied);
    // A ledger question: its state (overview.mjs questionState's names) and its batch, which opens in Focus.
    const question = row.category === 'questions' ? [h('span', { class: `badge plain ${row.state === 'carried' ? 'muted' : 'warn'}`, dataset: { state: row.state } },
      (S.ov.issues.state && S.ov.issues.state[row.state]) || row.state), ' ',
    h('a', { href: `#focus/batch/${row.batchId}`, class: 'wk-batch' }, row.batchId), ' '] : null;
    return h('li', { class: 'wk-row', dataset: { category: row.category } },
      h('span', { class: 'wk-tag' }, O.tag[row.category] || row.category),
      h('span', { class: 'wk-what', title: target }, question, row.category === 'questions' ? row.text : target,
        row.category === 'decisions' ? [row.state ? ` · ${row.state}` : '',
          row.irreversible ? h('strong', null, ' · ', O.irreversible) : null,
          ...['decisionPreview', 'importantChangesPreview', 'reasonPreview', 'evidencePreview'].filter((key) => row[key])
            .map((key) => h('span', { class: 'note' }, ' · ', row[key]))] : null),
      h('span', { class: 'wk-act' }, act));
  }
}
