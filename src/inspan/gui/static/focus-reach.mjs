// The reach of the Connections screen (focus.mjs FocusScreen), drawn: both ladders in short on the target
// card, and the Reach down and Reach up lenses with the breaks of their direction (focus.mjs reads the
// ladders and draws a break row). Methods of the screen: focus.mjs puts them on its prototype, so `this` is the screen.
import { STATUS_MARK, h, layerVar } from './dom.mjs';
import { S } from './i18n.mjs';
import { BREAKS_MAX, DIRS, STEPS, STEP_MARKS, ladderState, layerPill, reachQuery } from './focus-rules.mjs';

export class FocusReach {
  // --- the reach, drawn ---------------------------------------------------------------------------------
  // Both ladders in short: for each direction the seven steps (● the Nodes of that layer reached through
  // confirmed Edges, ◌ those only suggested Edges add, the files bound to them) and the number of
  // breaks. Each part stands in its place from the first drawing of the card and says how it is.
  cardLadder() {
    return h('div', { class: 'fx-ladder', role: 'group', 'aria-label': S.focus.reach.ladder }, DIRS.map((dir) => {
      const part = this.ladder[dir];
      const state = ladderState(part);
      const R = S.focus.reach;
      const body = state === 'shown' ? this.stepGrid(dir, part.answer) : state === 'failed' ? this.ladderFailure(dir, part.error)
        : h('p', { class: 'note fx-lnote' }, state === 'empty' ? R.empty[dir] : R.reading);
      return h('section', { class: 'fx-lpart', 'data-dir': dir, 'data-state': state, 'aria-labelledby': `fx-lhead-${dir}` },
        h('header', { class: 'fx-lhead' }, h('h4', { id: `fx-lhead-${dir}`, tabindex: '-1', 'data-act': 'lhead', 'data-at': dir }, R.short[dir]),
          state === 'shown' ? this.breaksCount(dir, part.answer.breaks.total) : null),
        body);
    }));
  }

  // The seven steps of one direction across the card: a column a layer, a row a number.
  stepGrid(dir, answer) {
    const R = S.focus.reach;
    const steps = answer.steps.slice(0, STEPS);
    return h('table', { class: 'fx-lsteps' }, h('caption', { class: 'sr-only' }, R.steps(R.short[dir])),
      h('thead', null, h('tr', null, h('td', null), steps.map((step) => h('th', { scope: 'col', style: { '--lc': layerVar(step.layer) } }, step.layer)))),
      h('tbody', null, STEP_MARKS.map((mark) => h('tr', null, h('th', { scope: 'row', title: R.markTitle[mark] }, this.markName(mark, true)),
        steps.map((step) => h('td', null, this.number(dir, step[mark], { layer: step.layer, mark }, 'lnum')))))));
  }

  // The name of a number of a step: its symbol (a word for a screen reader) for the Nodes, a word for the files.
  markName(mark, short) {
    const R = S.focus.reach;
    if (mark === 'files') return R.mark.files;
    return [h('span', { 'aria-hidden': 'true' }, STATUS_MARK[mark]), short ? h('span', { class: 'sr-only' }, ` ${R.mark[mark]}`) : ` ${R.mark[mark]}`];
  }

  // A number of a ladder: above 0 a button that opens its list (find.mjs), whose total is this number;
  // 0 is text that opens nothing, as every 0 of the page.
  number(dir, count, { layer = null, mark = null }, act) {
    if (!count) return h('span', { class: 'fx-lzero' }, '0');
    const label = S.focus.reach.opens(count, mark, layer, S.focus.reach.short[dir]);
    return h('button', { type: 'button', class: 'link fx-lnum', title: label, 'aria-label': label, 'data-act': act, 'data-at': `${dir}/${layer || 'all'}/${mark || 'all'}`,
      onclick: () => this.openList(reachQuery(this.target, dir, { layer, mark })) }, String(count));
  }

  breaksCount(dir, total) {
    const R = S.focus.reach;
    return h('span', { class: 'fx-lbreaks' }, total ? [R.breaksName, ' ', this.number(dir, total, { mark: 'breaks' }, 'lnum')] : R.noBreakShort);
  }

  // A ladder that could not be read: one line (the page reads it again with the rest when the status is
  // back), and [Try again] for that direction alone. The rest of the screen stays.
  ladderFailure(dir, error) {
    const code = error.code || '';
    return h('p', { class: 'error fx-lfail', role: 'alert', title: error.message || null, dataset: { code } }, S.focus.reach.failed, ' ', h('code', null, code || 'ERROR'), ' ',
      h('button', { type: 'button', class: 'retry small', 'data-act': 'lretry', 'data-at': dir, onclick: () => this.retryLadder(dir) }, S.retry));
  }

  // A Reach lens: the steps and the totals of that direction, every number a way to its list, and its
  // breaks: the first 10 with why each one is a break, and a way to all of them.
  reachLens(dir) {
    const R = S.focus.reach;
    const part = this.ladder[dir];
    const state = ladderState(part);
    const answer = part.answer;
    let body = null;
    if (state === 'reading') body = h('p', { class: 'note fx-lnote' }, R.reading);
    else if (state === 'failed') body = this.ladderFailure(dir, part.error);
    else if (state === 'empty') body = h('p', { class: 'fx-rempty' }, R.empty[dir]);
    else {
      const stepFiles = answer.steps.slice(0, STEPS).reduce((sum, step) => sum + step.files, 0);
      body = [answer.cut ? h('p', { class: 'fx-cut note', role: 'note' }, S.focus.cutChars(answer.cut.chars)) : null,
        this.stepTable(dir, answer),
        h('p', { class: 'note fx-rnote' }, R.every, ' ', this.number(dir, answer.total.nodes, {}, 'rnum')), // the server's count of the list it opens
        answer.total.files ? h('p', { class: 'note fx-rnote' }, stepFiles === answer.total.files ? R.filesOnce : R.filesFewer(stepFiles, answer.total.files)) : null,
        this.breaksBlock(dir, answer)];
    }
    return h('section', { class: 'fx-reach', 'data-dir': dir, 'data-state': state, 'aria-labelledby': 'fx-reach-head' },
      h('h4', { id: 'fx-reach-head', tabindex: '-1', 'data-act': 'lhead', 'data-at': dir }, R.head[dir]),
      h('p', { class: 'note fx-lead' }, R.lead[dir]), body);
  }

  // The seven steps and the totals, a row a layer.
  stepTable(dir, answer) {
    const R = S.focus.reach;
    const names = this.layerNames();
    const cells = (numbers, layer) => STEP_MARKS.map((mark) => h('td', null, this.number(dir, numbers[mark], { layer, mark }, 'rnum')));
    return h('table', { class: 'fx-rsteps' }, h('caption', { class: 'sr-only' }, R.steps(R.short[dir])),
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, R.layer), STEP_MARKS.map((mark) => h('th', { scope: 'col', title: R.markTitle[mark] }, this.markName(mark, false))))),
      h('tbody', null, answer.steps.slice(0, STEPS).map((step) => h('tr', null, h('th', { scope: 'row' }, layerPill(step.layer), names[step.layer] ? h('span', { class: 'fx-lname' }, names[step.layer]) : null),
        cells(step, step.layer)))),
      h('tfoot', null, h('tr', null, h('th', { scope: 'row' }, R.total), cells(answer.total, null))));
  }

  breaksBlock(dir, answer) {
    const R = S.focus.reach;
    const { total } = answer.breaks;
    const rows = answer.breaks.rows.slice(0, BREAKS_MAX);
    return h('section', { class: 'fx-breaks', 'aria-labelledby': 'fx-breaks-head' },
      h('h5', { id: 'fx-breaks-head' }, R.breaksName, ' ', this.number(dir, total, { mark: 'breaks' }, 'rnum')),
      h('p', { class: 'note' }, total ? R.breaksLead : R.noBreaks),
      rows.length ? h('ul', { class: 'fx-brks' }, rows.map((row, at) => this.breakRow(row, at))) : null,
      total > rows.length ? h('p', { class: 'fx-allbrk' }, h('button', { type: 'button', class: 'small', 'data-act': 'allbreaks',
        onclick: () => this.openList(reachQuery(this.target, dir, { mark: 'breaks' })) }, R.allBreaks(total))) : null);
  }
}
