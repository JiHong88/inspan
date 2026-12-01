// Where the target came from and what wrote it, drawn on the Connections screen (focus.mjs FocusScreen):
// the card's source and last-ChangeSet lines and the Source lens (focus.mjs reads them). Methods of the
// screen: focus.mjs puts them on its prototype, so `this` is the screen.
import { errorBox, h, restartButton } from './dom.mjs';
import { S } from './i18n.mjs';
import { ROWS, approvalWords, fitRows, historyQuery, ledgerCutWords, lensParts } from './focus-rules.mjs';

export class FocusSource {
  // --- where the target came from, drawn -----------------------------------------------------------------
  // The card's two lines: the input batch that created the Node with its documents and how they are cited,
  // and the ChangeSet that wrote its record last with its approval and the number of its history. They stand
  // in their place from the first drawing of the card and say how they are; when they cannot be read the
  // card says so in one line, and the rest of it stays.
  cardSource() {
    const part = this.source;
    if (!part) return null;
    const C = S.focus.source;
    if (part.state === 'failed') {
      const code = part.error.code || '';
      return h('p', { class: 'error fx-src fx-lfail', role: 'alert', title: part.error.message || null, dataset: { code } }, C.failed, ' ', h('code', null, code || 'ERROR'), ' ',
        h('button', { type: 'button', class: 'retry small', 'data-act': 'srcretry', onclick: () => this.retrySource('srcretry') }, S.retry));
    }
    if (part.state !== 'shown') return h('p', { class: 'note fx-src', 'data-state': 'reading' }, C.reading);
    const { line, last, ledger } = part.answer;
    return h('div', { class: 'fx-src', 'data-state': line.state, role: 'group', 'aria-label': C.label },
      h('p', { class: 'fx-srcline' }, this.sourceLine(line, ledger)), h('p', { class: 'fx-lastline' }, this.lastLine(last, part)));
  }

  // The source line in the contract's words (source-contract.json 3.1): the batch, the first document and
  // "+N" of the others, how the Node is cited; or why there is none, with the ChangeSet that created the Node.
  sourceLine(line, ledger) {
    const C = S.focus.source;
    const O = S.focus.other;
    const made = line.change ? [' · ', C.created, ' ', this.changeLink(line.change.id, 'srcchange')] : null;
    if (line.state === 'source') {
      const { first, total } = line.documents;
      return [C.head, ' ', C.batch, ' ', this.batchLink(line.batch.id, 'srcbatch', C.batchTitle(line.batch.id, O.batchState[line.batch.state] || line.batch.state)),
        first ? [' · ', h('button', { type: 'button', class: 'link fx-path', title: O.open(O.kind.doc, first.path), 'data-act': 'srcdoc', onclick: () => this.openOther('doc', first.id) }, first.path),
          total > 1 ? [' ', h('span', { class: 'fx-more', title: C.moreTitle(total - 1) }, C.more(total - 1))] : null] : null,
        ' · ', C.citation[line.citation] || line.citation];
    }
    if (line.state === 'not_from_ledger') return [this.notFromLedger(line, ledger), made];
    if (line.state === 'no_ledger') return [C.noLedger, ' ', line.cli ? restartButton(line.cli, this.toast) : null, made];
    return [C.unreadable(line.error ? line.error.message : ''), made];
  }

  // Why no batch of this ledger made the Node (3.1): a ChangeSet record created it (a manual Proposal, or a
  // newer ledger revision), or no ChangeSet record of the model created it.
  notFromLedger(line, ledger) {
    const C = S.focus.source;
    const revision = ledger ? ledger.revision : '?';
    return line.change ? C.notFromLedger(revision) : C.noRecord(revision);
  }

  // The last-ChangeSet line (3.2): the ChangeSet, the action of its operation on the Node and the approval in
  // words, then the number of the Node's history: "…" until it is here, 0 as text, a number as the way to the list.
  lastLine(last, part) {
    const C = S.focus.last;
    let said = C.none;
    if (last.error) said = C.failed(last.error.message);
    else if (last.change) said = [C.head, ' ', this.changeLink(last.change.id, 'lastchange'), ' · ', S.focus.action[last.change.action] || last.change.action, ' · ', approvalWords(last.approval)];
    const { history } = part;
    const open = () => this.openList(historyQuery(part.id));
    let number;
    if (history.state === 'shown' && history.total === 0) number = h('span', { class: 'fx-hist' }, C.history(0));
    else if (history.state === 'shown') {
      number = h('button', { type: 'button', class: 'link fx-hist', title: C.historyTitle(history.total), 'aria-label': C.historyTitle(history.total), 'data-act': 'history', onclick: open },
        C.historyOpen(history.total));
    } else if (history.state === 'failed') {
      number = h('button', { type: 'button', class: 'link fx-hist', title: C.historyFailedTitle, 'aria-label': C.historyFailedTitle, 'data-act': 'history', onclick: open }, C.historyFailed);
    } else number = h('span', { class: 'fx-hist note', 'aria-busy': 'true' }, C.historyReading);
    return [said, ' · ', number];
  }

  // A ChangeSet, an input batch and a document of the ledger's index as links to their screens.
  changeLink(id, act, at = null) {
    const O = S.focus.other;
    return h('button', { type: 'button', class: 'link fx-id', title: O.open(O.kind.change, id), 'data-act': act, 'data-at': at, onclick: () => this.openOther('change', id) }, id);
  }

  batchLink(id, act, title = null, at = null) {
    const O = S.focus.other;
    return h('button', { type: 'button', class: 'link fx-id', title: title || O.open(O.kind.batch, id), 'data-act': act, 'data-at': at, onclick: () => this.openOther('batch', id) }, id);
  }

  docLink(doc, at) {
    const O = S.focus.other;
    return [h('span', { class: 'pill' }, doc.classification),
      h('button', { type: 'button', class: 'small fx-odoc', title: O.open(O.kind.doc, doc.path), 'data-act': 'odoc', 'data-at': at, onclick: () => this.openOther('doc', doc.id) }, O.openDoc)];
  }

  // The Source lens: the card beside the sections the Node was made from (source-contract.json 3.5).
  sourceShown() {
    return h('div', { class: 'fx-cols reach source' }, this.card(this.answer.result), this.sourceLens());
  }

  sourceLens() {
    const L = S.focus.srcLens;
    const part = this.source;
    const state = part ? part.state : 'reading';
    const body = state === 'shown' ? this.sourceBody(part.answer) : state === 'failed'
      ? [errorBox(part.error), h('button', { type: 'button', class: 'retry small', 'data-act': 'slretry', onclick: () => this.retrySource('slretry') }, S.retry)]
      : h('p', { class: 'note fx-lnote' }, L.reading);
    return h('section', { class: 'fx-srclens', 'data-state': state, 'aria-labelledby': 'fx-srclens-head', 'aria-busy': String(state === 'reading') },
      h('h4', { id: 'fx-srclens-head', tabindex: '-1', 'data-act': 'srchead' }, L.head), h('p', { class: 'note fx-lead' }, L.lead), body);
  }

  // The parts of the lens (the Node's own citations, those through a file, the approximate ones), each by
  // document, 6 rows a document and the way to every row; the batches the ledger names for the Node; the
  // ChangeSet that created it; the questions its batch recorded. Without a readable ledger: why, and the way out.
  sourceBody(answer) {
    const L = S.focus.srcLens;
    const C = S.focus.source;
    const { line, lens } = answer;
    const made = line.change ? h('p', { class: 'fx-screated' }, L.createdBy, ' ', this.changeLink(line.change.id, 'lchange')) : null;
    if (lens === null) {
      return [h('p', { class: 'fx-rempty' }, line.state === 'ledger_unreadable' ? C.unreadable(line.error ? line.error.message : '') : C.noLedger),
        line.state === 'no_ledger' && line.cli ? h('p', { class: 'fl-cli' }, restartButton(line.cli, this.toast)) : null, made];
    }
    const id = this.source.id;
    const route = (params) => ({ path: `/api/focus/node/${encodeURIComponent(id)}/source/group`, params });
    const parts = lensParts(lens).filter(({ part }) => part.sections > 0);
    const cut = ledgerCutWords(answer.cut);
    // While a list is open into a page, the last document groups draw fewer rows; the batches and the questions keep theirs (fitRows).
    const fitted = fitRows(parts.flatMap(({ name, groups }) => groups.map((group) => [`${name}/${group.document.id}`, Math.min(ROWS, group.rows.length)])), this.source.open,
      Math.min(ROWS, lens.batches.rows.length) + Math.min(ROWS, lens.questions.rows.length));
    return [this.ledgerNote(answer.ledger),
      cut.length ? h('p', { class: 'fx-cut note', role: 'note' }, cut.join(' ')) : null,
      line.state === 'not_from_ledger' ? h('p', { class: 'note' }, this.notFromLedger(line, answer.ledger)) : null,
      parts.length ? parts.map((part) => this.sourcePart(part, route, fitted)) : h('p', { class: 'fx-rempty' }, L.noSections),
      made, this.sourceBatches(lens.batches), this.sourceQuestions(lens.questions, line.batch)];
  }

  sourcePart({ name, part, groups, line, leftOut }, route, fitted) {
    const L = S.focus.srcLens;
    const O = S.focus.other;
    const origin = name === 'approximate'
      ? [part.batch ? [' · ', L.origin, ' ', this.batchLink(part.batch, 'sorigin')] : null, ' · ', part.best ? L.bestNote(part.score) : L.noBest] : null;
    return h('section', { class: `fx-spart ${name}`, 'data-part': name, 'aria-labelledby': `fx-spart-${name}` },
      h('h5', { id: `fx-spart-${name}` }, L.part[name], ' ', h('span', { class: 'fx-gtypes' }, L.partCount(part.sections, part.documents))),
      h('p', { class: 'note' }, O.line[line], origin),
      groups.map((group) => {
        const key = `${name}/${group.document.id}`;
        return this.pagedGroup(this.source, key, { name: group.document.path, total: group.total, rows: group.rows, most: fitted.get(key), route: route({ part: name, document: group.document.id }),
          level: 'h6', line, head: this.docLink(group.document, key), draw: (row, at) => this.sectionRow(row, at, key) });
      }),
      // The way to every section of the part is a list, not a document: it draws no line (the 20 lines are the document groups'),
      // as the all-sections group of batch Focus; the note above says the part's line shape in words.
      leftOut ? this.pagedGroup(this.source, name, { name: L.every(L.part[name]), total: part.sections, rows: [], most: 0, route: route({ part: name }), level: 'h6',
        lead: O.leftOut(leftOut), draw: (row, at) => this.sectionRow(row, at, name) }) : null);
  }

  sourceBatches(batches) {
    const L = S.focus.srcLens;
    const O = S.focus.other;
    const rows = batches.rows.slice(0, ROWS);
    return h('section', { class: 'fx-sbatches', 'aria-labelledby': 'fx-sbatches-head' }, h('h5', { id: 'fx-sbatches-head' }, L.batches, ' ', String(batches.total)),
      rows.length ? h('ul', { class: 'fx-rows' }, rows.map((row, at) => h('li', null, h('button', { type: 'button', class: 'fx-row', title: O.open(O.kind.batch, row.id), 'data-act': 'sbatch',
        'data-at': String(at), onclick: () => this.openOther('batch', row.id) },
      h('code', { class: 'key' }, row.id), h('span', { class: 'fx-title' }, O.batchState[row.state] || row.state), row.creating ? h('span', { class: 'fx-type' }, L.creating) : null))))
        : h('p', { class: 'note' }, L.noBatches),
      batches.total > rows.length ? h('p', { class: 'note' }, O.moreRows(batches.total - rows.length)) : null);
  }

  // The questions the creating batch recorded: 6, and the way to all of them (the list's total is this one).
  sourceQuestions(questions, batch) {
    const L = S.focus.srcLens;
    const O = S.focus.other;
    const rows = questions.rows.slice(0, ROWS);
    return h('section', { class: 'fx-squestions', 'aria-labelledby': 'fx-squestions-head' },
      h('h5', { id: 'fx-squestions-head' }, L.questions, ' ', String(questions.total), questions.blocking ? ` · ${O.blockingCount(questions.blocking)}` : null),
      rows.length ? h('ul', { class: 'fx-rows' }, rows.map((row, at) => this.questionRow(row, at, 'squestions'))) : h('p', { class: 'note' }, L.noQuestions),
      questions.total > rows.length && batch ? h('p', { class: 'fx-allbrk' }, h('button', { type: 'button', class: 'small', 'data-act': 'allq', 'aria-label': L.allQuestionsName(questions.total),
        onclick: () => this.openList({ kind: 'questions', batch: batch.id }) }, L.allQuestions(questions.total))) : null);
  }
}
