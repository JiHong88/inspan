// The Rule scope lens of the Connections screen (focus.mjs FocusScreen), drawn: what Core judges of the files
// a rule's globs match (focus.mjs reads it), and the command that prints what a screen of the tab shows.
// Methods of the screen: focus.mjs puts them on its prototype, so `this` is the screen.
import { cliButton, errorBox, h } from './dom.mjs';
import { S } from './i18n.mjs';
import { FOCUS_ROWS, GLOBS, ISSUES_MAX, ROWS, bindingWords, focusCutWords, scopeCounts } from './focus-rules.mjs';

export class FocusScope {
  // --- the rule's scope, drawn -------------------------------------------------------------------------
  // The Rule scope lens: the card beside what Core judges of the rule's scope (`inspan rules <id>`).
  scopeShown() {
    return h('div', { class: 'fx-cols reach scope' }, this.card(this.answer.result), this.scopeLens());
  }

  scopeLens() {
    const R = S.focus.rule;
    const part = this.scope;
    const state = part ? part.state : 'reading';
    const body = state === 'shown' ? this.scopeBody(part.answer) : state === 'failed'
      ? [errorBox(part.error), h('button', { type: 'button', class: 'retry small', 'data-act': 'sretry', onclick: () => this.retryScope() }, S.retry)]
      : h('p', { class: 'note fx-lnote' }, R.reading);
    return h('section', { class: 'fx-scope', 'data-state': state, 'aria-labelledby': 'fx-scope-head', 'aria-busy': String(state === 'reading') },
      h('h4', { id: 'fx-scope-head', tabindex: '-1', 'data-act': 'shead' }, R.head), h('p', { class: 'note fx-lead' }, R.lead), body);
  }

  // What Core says of the scope: its state, the command that prints it, the globs and what is wrong with
  // them, every count (each a way to its list of files), the files that deviate and the folders of the
  // files that are not judged. A Node that declares no scope says so, and leads to its connections.
  scopeBody(answer) {
    const R = S.focus.rule;
    const { target, status, patterns, issues, coverage, deviates, unjudged } = answer;
    const counts = scopeCounts(target.id, coverage);
    const command = this.command(answer.cli, null, R.prints);
    if (status === 'unscoped') {
      const bound = counts.find((count) => count.name === 'boundOutsideScope');
      return [h('p', { class: 'fx-rempty' }, R.unscoped(`${target.key} ${target.title}`)), command,
        h('p', { class: 'fx-scounts' }, h('span', { class: 'fx-scount' }, R.count.boundOutsideScope, ' ', this.scopeNumber(bound))),
        h('p', null, h('button', { type: 'button', class: 'small', 'data-act': 'connections', onclick: () => this.switchLens('connections') }, R.toConnections(target.key)))];
    }
    const rest = (list, rows) => (list.total > rows ? h('p', { class: 'note' }, R.moreRows(list.total - rows)) : null);
    const globs = patterns.rows.slice(0, FOCUS_ROWS);
    const wrong = issues.rows.slice(0, ISSUES_MAX);
    const deviating = deviates.rows.slice(0, FOCUS_ROWS);
    const folders = unjudged.folders.slice(0, ROWS);
    return [
      h('p', { class: 'fx-rstatus' }, R.status[status] || status, target.lifecycle === 'deprecated' ? [' ', R.deprecated] : null),
      command,
      ...focusCutWords(answer.cut).length ? [h('p', { class: 'fx-cut note', role: 'note' }, focusCutWords(answer.cut).join(' '))] : [],
      h('div', { class: 'fx-sglobs' }, h('h5', null, R.patterns, ' ', String(patterns.total)),
        globs.length ? h('ul', { class: 'fx-sglob' }, globs.map((pattern) => h('li', null, h('code', null, pattern)))) : h('p', { class: 'note' }, R.noPatterns),
        rest(patterns, globs.length)),
      issues.total ? h('div', { class: 'fx-sissues' }, h('h5', null, R.issues, ' ', String(issues.total)),
        h('ul', null, wrong.map((issue) => h('li', null, issue.pattern === null ? h('span', { class: 'note' }, R.notText) : h('code', null, issue.pattern), ' — ', issue.problem))),
        rest(issues, wrong.length)) : null,
      // One count after another, set apart by ' · ' in the text itself: for the eye and for a screen reader alike.
      h('div', { class: 'fx-scounts', role: 'group', 'aria-label': R.counts }, counts.map((count, i) => [i ? ' · ' : null, h('span', { class: 'fx-scount', title: R.countTitle[count.name] },
        `${R.count[count.name]} `, this.scopeNumber(count))])),
      h('section', { class: 'fx-sdev', 'aria-labelledby': 'fx-sdev-head' },
        h('h5', { id: 'fx-sdev-head' }, R.deviates, ' ', h('span', { class: 'fx-snum' }, String(coverage.deviates))), // its list: the count above, and All N
        h('p', { class: 'note' }, deviates.total ? R.deviatesLead : R.noDeviates),
        deviating.length ? h('ul', { class: 'fx-rows fx-sdevrows' }, deviating.map((row, at) => this.scopeFileRow(row, at))) : null,
        deviates.total > deviating.length ? h('p', { class: 'fx-allbrk' }, h('button', { type: 'button', class: 'small', 'data-act': 'alldev',
          onclick: () => this.openList({ kind: 'files', rule: target.id, judgement: 'deviates' }) }, R.allDeviates(deviates.total))) : null),
      h('section', { class: 'fx-sunj', 'aria-labelledby': 'fx-sunj-head' },
        h('h5', { id: 'fx-sunj-head' }, R.unjudged, ' ', h('span', { class: 'fx-snum' }, String(coverage.unjudged))),
        h('p', { class: 'note' }, unjudged.total ? R.unjudgedLead : R.noUnjudged),
        folders.length ? h('ul', { class: 'fx-rows' }, folders.map((row) => h('li', { class: 'fx-row fx-folder' },
          h('span', { class: 'fx-path', title: row.path || null }, this.folderPath(row.path, row.rest)), h('span', { class: 'fx-type' }, S.focus.group.files(row.files))))) : null,
        rest({ total: unjudged.folders.length }, folders.length)),
    ];
  }

  // A count of the scope: above 0 a button that opens its list of files, whose total is this count; 0, and
  // a count that has no list (`judged`), is text.
  scopeNumber(count) {
    const R = S.focus.rule;
    if (!count.query) return h('span', { class: count.n ? 'fx-snum' : 'fx-lzero' }, String(count.n));
    const label = R.countName(R.count[count.name], count.n);
    return h('button', { type: 'button', class: 'link fx-lnum', title: label, 'aria-label': label, 'data-act': 'snum', 'data-at': count.name,
      onclick: () => this.openList(count.query) }, String(count.n));
  }

  // A file that deviates: its path (a press opens the file's screen), its own state, its bindings and the
  // globs that put it in the scope.
  scopeFileRow(row, at) {
    const named = row.why.matched.slice(0, GLOBS);
    return h('li', { class: 'fx-sfile' },
      h('button', { type: 'button', class: 'fx-row', title: row.path, 'data-act': 'dev', 'data-at': String(at), onclick: () => this.openOther('file', row.id) },
        h('span', { class: 'fx-path' }, row.path), row.condition ? h('span', { class: 'pill' }, S.focus.group.condition[row.condition] || row.condition) : null),
      h('p', { class: 'fx-bwhy note' }, bindingWords(row.bindings, row.bindingTotal), ' · ', S.find.list.why.glob, ' ',
        named.map((pattern, i) => [i ? ', ' : null, h('code', null, pattern)]), row.why.matchedTotal > named.length ? ` ${S.find.list.whyMore.more(row.why.matchedTotal - named.length)}` : null));
  }

  // The command the server names for what is shown, as a button that copies it, and where its number is;
  // or that no command prints it.
  command(cli, field, prints) {
    const L = S.find.list;
    if (cli === null) return h('p', { class: 'fl-cli note' }, L.noCommand);
    return h('p', { class: 'fl-cli' }, L.cli, ' ', cliButton(cli, this.toast), ' ', h('span', { class: 'note' }, field === null ? prints : field === '' ? L.fieldList : L.field(field)));
  }
}
