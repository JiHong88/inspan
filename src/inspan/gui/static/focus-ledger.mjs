// The screens of the ledger on the Connections tab (focus.mjs FocusScreen), drawn: a document of the
// ledger's index, an input batch and a ChangeSet (focus.mjs reads them), and the rows the Source lens
// shares with them. Methods of the screen: focus.mjs puts them on its prototype, so `this` is the screen.
import { h, localTime, restartButton } from './dom.mjs';
import { S } from './i18n.mjs';
import { LAYERS, ROWS, SECTION_MARK, SECTION_STATES, SOURCE_CAPS, approvalWords, fitRows, layerPill, ledgerCutWords, operationTarget, statusMark } from './focus-rules.mjs';

export class FocusLedger {
  // A screen of the ledger on a server that reads none, or whose ledger cannot be read (gui.unavailable):
  // why, and the way out the server names (the line that starts it with a ledger, or the error).
  unavailable(unavailable, kind, id) {
    const O = S.focus.other;
    const none = unavailable.state === 'no_ledger';
    return h('section', { class: `fx-start ${none ? 'noledger' : 'unreadable'}` }, h('div', { class: 'meta' }, h('span', { class: 'pill' }, kind), h('code', null, id)),
      h('h3', { tabindex: '-1', 'data-act': 'title' }, none ? O.noLedger : O.unreadable),
      none ? [h('p', { class: 'fx-lead' }, O.noLedgerLead), unavailable.cli ? h('p', { class: 'fl-cli' }, restartButton(unavailable.cli, this.toast)) : null]
        : [h('p', { class: 'fx-lead' }, O.unreadableLead), unavailable.error ? h('p', { class: 'note' }, h('code', null, unavailable.error.code), ' ', unavailable.error.message || '') : null]);
  }

  // The ledger file the server reads, named on the screens of the ledger (D5).
  ledgerNote(ledger) {
    return ledger ? h('p', { class: 'note fx-ledger' }, S.focus.other.ledger(ledger.revision, ledger.path)) : null;
  }

  // A section of a document: its state by symbol and word, its heading (or that the index keeps the whole file
  // as one section), whether it is the closest heading of an approximate source, and the number of Nodes made
  // from it (text: no list of them exists). A row of every section of a part names its document, which opens.
  sectionRow(row, at, key) {
    const O = S.focus.other;
    const made = Object.hasOwn(row, 'others') ? O.others(row.others) : O.nodesOf(row.nodes);
    const doc = Object.hasOwn(row, 'document') ? row.document : null;
    return h('li', { class: 'fx-row fx-sec' },
      h('span', { class: 'fx-st', 'aria-hidden': 'true' }, SECTION_MARK[row.state] || '?'), h('span', { class: 'fx-sstate' }, O.sectionState[row.state] || row.state),
      h('span', { class: 'fx-title', title: row.wholeFile ? O.wholeFile : row.heading }, row.wholeFile ? O.wholeFile : row.heading), // cut to its cell: whole in the title
      Object.hasOwn(row, 'best') && row.best ? h('span', { class: 'pill' }, S.focus.srcLens.best) : null,
      h('span', { class: 'fx-type' }, made),
      doc ? h('button', { type: 'button', class: 'link small fx-path', title: O.open(O.kind.doc, doc.path), 'data-act': 'odoc', 'data-at': `${key}/${at}`,
        onclick: () => this.openOther('doc', doc.id) }, doc.path) : null);
  }

  // A Node made from a document or by an input batch: layer, key, title, type, lifecycle and, in words,
  // whether a section cites it exactly. A press opens it with the lens of that entry (wiring.mjs defaultLens).
  madeRow(row, at, key, entry) {
    const O = S.focus.other;
    return h('li', null, h('button', { type: 'button', class: 'fx-row', title: `${row.key} ${row.title}`, 'data-act': 'orow', 'data-at': `${key}/${at}`, onclick: () => this.walkFromOther(row, entry) },
      layerPill(row.layer), h('code', { class: 'key' }, row.key), h('span', { class: 'fx-title' }, row.title), h('span', { class: 'fx-type' }, row.type),
      h('span', { class: 'fx-life' }, S.focus.lifecycle[row.lifecycle] || row.lifecycle), h('span', { class: 'fx-cite' }, row.exact ? O.exact : O.approximate)));
  }

  batchRow(row, at, key) {
    const O = S.focus.other;
    return h('li', null, h('button', { type: 'button', class: 'fx-row', title: O.open(O.kind.batch, row.id), 'data-act': 'obatch', 'data-at': `${key}/${at}`, onclick: () => this.openOther('batch', row.id) },
      h('code', { class: 'key' }, row.id), h('span', { class: 'fx-title' }, O.batchState[row.state] || row.state), h('span', { class: 'fx-type' }, O.sectionsHere(row.sections)),
      row.proposalId ? h('code', { class: 'fx-unit' }, row.proposalId) : null));
  }

  // A recorded question: blocking in words, its text, and its batch (a link, unless that batch is on screen).
  questionRow(row, at, key) {
    const O = S.focus.other;
    const here = this.other && this.other.kind === 'batch' && this.other.id === row.batchId;
    return h('li', { class: 'fx-row fx-q' }, h('span', { class: 'fx-qb' }, row.blocking ? O.blocking : O.notBlocking), h('span', { class: 'fx-title' }, row.text),
      here ? null : this.batchLink(row.batchId, 'qbatch', null, `${key}/${at}`));
  }

  textRow(row) {
    return h('li', { class: 'fx-row fx-text' }, h('span', { class: 'fx-title' }, typeof row === 'string' ? row : row.text)); // a page of the group route: {text}
  }

  // A number of a state of document Focus: above 0 the way to the list of its sections (the number is its
  // total), which opens under the numbers; 0 is text.
  stateNumber(state, n) {
    const D = S.focus.other.doc;
    if (!n) return h('span', { class: 'fx-lzero' }, '0');
    const open = this.other.open && this.other.open.key === state;
    const label = D.stateTitle(S.focus.other.sectionState[state], n);
    return h('button', { type: 'button', class: 'link fx-lnum', title: label, 'aria-label': label, 'aria-expanded': String(Boolean(open)), 'data-act': 'fmore', 'data-at': state,
      onclick: () => (open ? this.foldGroup(this.other) : this.expandGroup(this.other, state, this.otherRoute({ group: state }), 0)) }, String(n));
  }

  // A document of the ledger's index: its path, kind and split, the ledger it is read from, its registered
  // file, its sections by state (each number opens its sections), the open ones, the Nodes made from it by
  // layer (exact solid, approximate dashed), its batches and the questions recorded about it.
  docShown(answer) {
    const O = S.focus.other;
    const D = O.doc;
    const { target, states, open, nodes, batches, questions, file } = answer;
    const route = (group) => this.otherRoute({ group });
    const names = this.layerNames();
    const cut = ledgerCutWords(answer.cut);
    const opened = this.other.open && SECTION_STATES.includes(this.other.open.key) ? this.other.open.key : null;
    return h('section', { class: 'fx-file fx-doc', 'aria-labelledby': 'fx-title' },
      h('div', { class: 'meta' }, h('span', { class: 'pill' }, O.kind.doc), h('span', { class: 'pill' }, target.classification), h('span', null, D.split[target.split] || target.split),
        h('code', null, target.id)),
      h('h3', { id: 'fx-title', class: 'fx-path', tabindex: '-1', 'data-act': 'title', title: target.path }, target.path),
      this.ledgerNote(answer.ledger),
      cut.length ? h('p', { class: 'fx-cut note', role: 'note' }, cut.join(' ')) : null,
      file ? h('p', { class: 'fx-dfile' }, D.file, ' ', h('button', { type: 'button', class: 'link fx-path', title: O.open(S.focus.file.kind, file.path), 'data-act': 'ofile',
        onclick: () => this.openOther('file', file.id) }, file.path)) : h('p', { class: 'note fx-dfile' }, D.noFile),
      this.command(answer.cli, answer.field, null),
      h('section', { class: 'fx-dstates', 'aria-labelledby': 'fx-dstates-head' }, h('h4', { id: 'fx-dstates-head' }, D.states(target.sections)),
        h('p', { class: 'fx-scounts', role: 'group', 'aria-label': D.statesLabel }, SECTION_STATES.map((state, i) => [i ? ' · ' : null,
          h('span', { class: 'fx-scount' }, h('span', { 'aria-hidden': 'true' }, `${SECTION_MARK[state]} `), `${O.sectionState[state]} `, this.stateNumber(state, states[state]))])),
        opened ? this.pagedGroup(this.other, opened, { name: D.inState(O.sectionState[opened]), total: states[opened], rows: [], most: 0, route: route(opened), level: 'h5',
          draw: (row, at) => this.sectionRow(row, at, opened) }) : null),
      this.pagedGroup(this.other, 'open', { name: D.open, total: open.total, rows: open.rows, route: route('open'), lead: D.openLead, empty: D.noOpen,
        draw: (row, at) => this.sectionRow(row, at, 'open') }),
      h('section', { class: 'fx-fbound', 'aria-labelledby': 'fx-dnodes-head' }, h('h4', { id: 'fx-dnodes-head' }, D.nodes(nodes.total, nodes.exact, nodes.approximate)),
        h('p', { class: 'note' }, nodes.layers.length ? D.nodesLead : D.noNodes),
        nodes.layers.slice(0, LAYERS.length).map((group) => this.pagedGroup(this.other, group.layer, { name: S.focus.group.layer(group.layer, names[group.layer] || ''), total: group.total,
          rows: group.rows, route: route(group.layer), layer: group.layer, level: 'h5', line: group.line,
          head: [h('span', { class: 'fx-gtypes' }, D.layerCounts(group.total, group.exact, group.approximate)), h('span', { class: 'sr-only' }, ` ${O.line[group.line] || ''}. `)],
          draw: (row, at) => this.madeRow(row, at, group.layer, 'doc') }))),
      this.pagedGroup(this.other, 'batches', { name: D.batches, total: batches.total, rows: batches.rows, route: route('batches'), empty: D.noBatches,
        draw: (row, at) => this.batchRow(row, at, 'batches') }),
      this.pagedGroup(this.other, 'questions', { name: O.questions, total: questions.total, rows: questions.rows, route: route('questions'), empty: D.noQuestions,
        head: questions.blocking ? h('span', { class: 'fx-gtypes' }, O.blockingCount(questions.blocking)) : null, draw: (row, at) => this.questionRow(row, at, 'questions') }));
  }

  // The ChangeSet a batch expects, with how the history has it: a link when the history has it, else that it
  // is not applied yet, or that its state is unknown when the history cannot be read (`unknown`); or that no
  // Proposal links the batch.
  expectedChange(change, act, at = null, unknown = false) {
    const O = S.focus.other;
    const B = O.batch;
    if (!change) return B.noChange;
    const applied = change.executionStatus !== null;
    const state = applied ? O.execution[change.executionStatus] || change.executionStatus : unknown ? B.unknownState : B.notApplied;
    return [B.expected, ' ', applied ? this.changeLink(change.id, act, at) : h('code', null, change.id), ' · ', state];
  }

  // An input batch: its state, the ledger revision it was made in, its Proposal and the ChangeSet that
  // Proposal expects (its execution state unknown, and why, when the history cannot be read), retired
  // Proposals, its sections by document, the Nodes it created (the number on their group is those the model
  // has now, the rows of its route), its questions and assumptions.
  batchShown(answer) {
    const O = S.focus.other;
    const B = O.batch;
    const { target, change, retired, historyError, sections, nodes, questions, assumptions } = answer;
    const route = (params) => this.otherRoute(params);
    const groups = sections.groups.slice(0, SOURCE_CAPS.batchGroupsMax);
    const left = Math.max(0, sections.documents - groups.length);
    const old = retired.rows.slice(0, ROWS);
    const cut = ledgerCutWords(answer.cut);
    return h('section', { class: 'fx-file fx-batch', 'aria-labelledby': 'fx-title' },
      h('div', { class: 'meta' }, h('span', { class: 'pill' }, O.kind.batch), h('span', { class: 'fx-bstate' }, O.batchState[target.state] || target.state),
        target.withdrawn && target.state !== 'withdrawn' ? h('span', null, B.withdrawn) : null), // a withdrawn state says it once
      h('h3', { id: 'fx-title', tabindex: '-1', 'data-act': 'title' }, target.id),
      h('p', { class: 'fx-bmeta' }, B.revision(target.revision), ' · ', target.proposalId ? [B.proposal, ' ', h('code', null, target.proposalId)] : B.noProposal),
      this.ledgerNote(answer.ledger),
      cut.length ? h('p', { class: 'fx-cut note', role: 'note' }, cut.join(' ')) : null,
      h('p', { class: 'fx-bchange' }, this.expectedChange(change, 'bchange', null, historyError !== null)),
      historyError ? h('p', { class: 'note fx-herror', role: 'note', title: historyError.code }, B.historyError(historyError.message)) : null,
      retired.total ? h('section', { class: 'fx-bretired', 'aria-labelledby': 'fx-bretired-head' }, h('h4', { id: 'fx-bretired-head' }, B.retired, ' ', String(retired.total)),
        h('ul', { class: 'fx-rows' }, old.map((row, at) => h('li', { class: 'fx-row' }, h('code', null, row.proposalId), ' · ',
          this.expectedChange(row.changeSetId === null ? null : { id: row.changeSetId, executionStatus: row.executionStatus }, 'rchange', String(at), historyError !== null)))),
        retired.total > old.length ? h('p', { class: 'note' }, O.moreRows(retired.total - old.length)) : null) : null,
      h('section', { class: 'fx-fbound', 'aria-labelledby': 'fx-bsec-head' }, h('h4', { id: 'fx-bsec-head' }, B.sections(sections.total, sections.documents)),
        // The command whose field is this number of sections (the batch's own row), beside it.
        this.command(answer.cli, answer.field, null),
        sections.total ? null : h('p', { class: 'note' }, B.noSections),
        groups.map((group) => {
          const key = `sections/${group.document.id}`;
          return this.pagedGroup(this.other, key, { name: group.document.path, total: group.total, rows: group.rows, route: route({ group: 'sections', document: group.document.id }),
            level: 'h5', head: this.docLink(group.document, key), draw: (row, at) => this.sectionRow(row, at, key) });
        }),
        left ? this.pagedGroup(this.other, 'sections', { name: B.allSections, total: sections.total, rows: [], most: 0, route: route({ group: 'sections' }), level: 'h5',
          lead: O.leftOut(left), draw: (row, at) => this.sectionRow(row, at, 'sections') }) : null),
      h('section', { class: 'fx-fbound', 'aria-labelledby': 'fx-bnodes-head' }, h('h4', { id: 'fx-bnodes-head' }, B.nodes),
        h('p', { class: 'note' }, B.nodeCounts(nodes.created, nodes.written, nodes.linked), nodes.total < nodes.created ? [' ', B.notNow(nodes.created - nodes.total)] : null),
        this.pagedGroup(this.other, 'nodes', { name: B.created, total: nodes.total, rows: nodes.rows, route: route({ group: 'nodes' }), level: 'h5', empty: B.noNodes,
          draw: (row, at) => this.madeRow(row, at, 'nodes', 'batch') })),
      this.pagedGroup(this.other, 'questions', { name: O.questions, total: questions.total, rows: questions.rows, route: route({ group: 'questions' }), empty: B.noQuestions,
        head: questions.blocking ? h('span', { class: 'fx-gtypes' }, O.blockingCount(questions.blocking)) : null, draw: (row, at) => this.questionRow(row, at, 'questions') }),
      this.pagedGroup(this.other, 'assumptions', { name: B.assumptions, total: assumptions.total, rows: assumptions.rows, route: route({ group: 'assumptions' }), empty: B.noAssumptions,
        draw: (row) => this.textRow(row) }));
  }

  // An operation's target on ChangeSet Focus: a Node opens itself and an Edge its `from` Node (both at
  // Connections, entry `change`), a file its screen; a target the model does not have now is text.
  targetRow(row, at, key) {
    const O = S.focus.other;
    const C = O.change;
    const goes = operationTarget(row);
    const button = (attrs, ...children) => h('li', null, h('button', { type: 'button', class: 'fx-row', 'data-act': 'otarget', 'data-at': `${key}/${at}`, ...attrs }, ...children));
    if (!goes) return h('li', { class: 'fx-row fx-gone' }, h('code', { class: 'key' }, row.id), h('span', { class: 'note' }, C.unreadable));
    if (goes.kind === 'file') {
      return button({ title: O.open(S.focus.file.kind, row.file.path), onclick: () => this.openOther('file', row.id) }, h('span', { class: 'pill' }, S.focus.file.kind),
        h('span', { class: 'fx-path' }, row.file.path));
    }
    if (row.edge) {
      const { edge } = row;
      return button({ title: C.edgeTitle(edge.from.key), onclick: () => this.walkFromOther(goes.node, 'change') }, statusMark(edge.status), layerPill(edge.from.layer),
        h('code', { class: 'key' }, edge.from.key), h('span', { class: 'fx-type' }, `${edge.type} →`), h('code', { class: 'key' }, edge.to.key));
    }
    return button({ title: `${row.node.key} ${row.node.title}`, onclick: () => this.walkFromOther(goes.node, 'change') }, layerPill(row.node.layer), h('code', { class: 'key' }, row.node.key),
      h('span', { class: 'fx-title' }, row.node.title));
  }

  attemptRow(row) {
    const O = S.focus.other;
    return h('li', { class: 'fx-row fx-attempt' }, h('code', { class: 'key' }, row.transactionId), h('span', { class: 'fx-title' }, O.execution[row.status] || row.status),
      row.createdAt ? h('span', { class: 'fx-type' }, localTime(row.createdAt)) : null, row.error ? h('code', { class: 'fx-unit' }, row.error) : null,
      row.requestHash ? h('code', { class: 'fx-hash', title: row.requestHash }, row.requestHash.slice(0, 12)) : null);
  }

  revertsWords(reverts) {
    const C = S.focus.other.change;
    const by = reverts.by.slice(0, ROWS);
    const parts = [];
    if (reverts.to) parts.push([C.revertsTo, ' ', reverts.to.available ? this.changeLink(reverts.to.id, 'revto') : [h('code', null, reverts.to.id), ' ', C.notAvailable]]);
    if (reverts.byTotal) {
      parts.push([C.revertedBy, ' ', by.map((id, i) => [i ? ', ' : null, this.changeLink(id, 'revby', String(i))]),
        reverts.byTotal > by.length ? ` ${S.focus.other.moreRows(reverts.byTotal - by.length)}` : null]);
    }
    return parts.length ? parts.map((part, i) => [i ? ' · ' : null, part]) : C.noReverts;
  }

  changeBatch(batch) {
    const O = S.focus.other;
    const C = O.change;
    if (batch.state === 'batch') return [this.batchLink(batch.id, 'cbatch'), ' ', `(${O.batchState[batch.batchState] || batch.batchState})`];
    if (batch.state === 'none') return C.noBatch;
    if (batch.state === 'no_ledger') return [C.batchNoLedger, ' ', batch.cli ? restartButton(batch.cli, this.toast) : null];
    return C.batchUnreadable;
  }

  // A ChangeSet: its status, where its record is and how it ran, its times, what triggered it, its approval
  // and request hash, the input batch it came from, what it reverts and what reverts it, its operations by
  // entity and action with their targets (at most 20 groups with rows; each group past them, `more`, is its
  // name and number, which opens its rows at its group route), its attempts and warnings.
  changeShown(answer) {
    const O = S.focus.other;
    const C = O.change;
    const { target, trigger, approval, requestHash, attempts, reverts, operations, warnings, batch } = answer;
    const groups = operations.groups.slice(0, SOURCE_CAPS.groupsMax);
    const rest = [...operations.groups.slice(SOURCE_CAPS.groupsMax).map(({ entity, action, total }) => ({ entity, action, total })), ...operations.more];
    const times = [['createdAt', target.createdAt], ['appliedAt', target.appliedAt], ['occurredAt', target.occurredAt]].filter(([, at]) => at);
    const cut = [answer.cut && Number.isInteger(answer.cut.groups) ? C.groupsCut(answer.cut.groups, operations.groupsTotal) : null, ...ledgerCutWords(answer.cut)].filter(Boolean);
    const keyOf = (group) => `${group.entity}.${group.action}`;
    // While a list is open into a page, the lists at the end of the screen draw fewer rows (fitRows).
    const fitted = fitRows([...groups.map((group) => [keyOf(group), Math.min(ROWS, group.rows.length)]), ['attempts', Math.min(ROWS, attempts.rows.length)],
      ['warnings', Math.min(ROWS, warnings.rows.length)]], this.other.open);
    const opGroup = (group, rows, most) => {
      const key = keyOf(group);
      return this.pagedGroup(this.other, key, { name: C.group(O.entity[group.entity] || group.entity, S.focus.action[group.action] || group.action), total: group.total, rows, most,
        route: this.otherRoute({ group: key }), level: 'h5', draw: (row, at) => this.targetRow(row, at, key) });
    };
    const fact = (name, value) => [h('dt', null, name), h('dd', null, value)];
    return h('section', { class: 'fx-file fx-change', 'aria-labelledby': 'fx-title' },
      h('div', { class: 'meta' }, h('span', { class: 'pill' }, O.kind.change), h('span', null, C.status[target.status] || target.status),
        h('span', null, O.execution[target.executionStatus] || target.executionStatus), h('span', null, C.source[target.source] || target.source)),
      h('h3', { id: 'fx-title', tabindex: '-1', 'data-act': 'title' }, target.id),
      times.length ? h('p', { class: 'fx-ctimes note' }, times.map(([name, at], i) => [i ? ' · ' : null, `${C.time[name]} ${localTime(at)}`])) : null,
      cut.length ? h('p', { class: 'fx-cut note', role: 'note' }, cut.join(' ')) : null,
      h('dl', { class: 'fx-cfacts' },
        fact(C.trigger, [`${trigger.entity} `, trigger.targetId ? h('code', null, trigger.targetId) : null, trigger.reason ? ` — ${trigger.reason}` : null]),
        fact(C.approval, approvalWords(approval, S, localTime, S.focus.approval.approvedFact)),
        fact(C.requestHash, requestHash === null ? C.noHash : h('code', { class: 'fx-hash', title: requestHash }, requestHash)),
        fact(C.batch, this.changeBatch(batch)),
        fact(C.reverts, this.revertsWords(reverts)),
        fact(C.impacts, String(answer.impacts))),
      this.command(answer.cli, null, C.prints),
      h('section', { class: 'fx-fbound', 'aria-labelledby': 'fx-cops-head' }, h('h4', { id: 'fx-cops-head' }, C.operations, ' ', String(operations.total)),
        h('p', { class: 'note' }, operations.total ? C.operationsLead : C.noOperations),
        groups.map((group) => opGroup(group, group.rows, fitted.get(keyOf(group)))),
        rest.length ? [h('p', { class: 'note fx-cmore' }, C.moreGroups(rest.length)), rest.map((group) => opGroup(group, [], 0))] : null),
      this.pagedGroup(this.other, 'attempts', { name: C.attempts, total: attempts.total, rows: attempts.rows, most: fitted.get('attempts'), route: this.otherRoute({ group: 'attempts' }),
        empty: C.noAttempts, draw: (row) => this.attemptRow(row) }),
      this.pagedGroup(this.other, 'warnings', { name: C.warnings, total: warnings.total, rows: warnings.rows, most: fitted.get('warnings'), route: this.otherRoute({ group: 'warnings' }),
        empty: C.noWarnings, draw: (row) => this.textRow(row) }));
  }
}
