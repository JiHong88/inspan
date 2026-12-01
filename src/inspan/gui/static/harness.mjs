// Harness band at the top of the overview: the stages a change passes (input → Proposal →
// approval → apply → model → code → checks), each with what this project holds there. Picking a
// stage says who acts and which commands run, and lights the path a change takes from there.
import { api } from './api.mjs';
import { clear, errorBox, h, localTime } from './dom.mjs';
import { S } from './i18n.mjs';

// One figure per harness stage, from the overview, status, history and (when served) bulk calls.
// `tone` marks a stage that needs a look; values are null when the source is not there.
// `bulkFailed`: the server has a ledger but /api/bulk could not read it (not "started without one").
export function harnessStages({ overview: o, status, history, bulk, bulkFailed = false }) {
  const im = o.implementation;
  const p = bulk && bulk.result ? bulk.result.progress : null;
  const items = history ? history.items : [];
  const pending = status && status.pending ? status.pending.length : 0;
  const runs = im.testRuns === null ? 'not_checked' : 'checked';
  // Totals over every ChangeSet come from the history call (`counts`); counting one page would cap them at the
  // page size (RECENT), so without totals a page that has more says so ("6+").
  const count = (key, fn) => {
    if (history && history.counts) return history.counts[key];
    const n = items.filter(fn).length;
    return history && history.hasMore ? `${n}+` : n;
  };
  return [
    { id: 'input', actor: 'human', value: p ? p.reflected : null, of: p ? p.total : null,
      ...(bulkFailed && !p ? { failed: true, tone: 'err' } : {}) },
    { id: 'proposal', actor: 'ai', value: history ? history.total : null },
    { id: 'approval', actor: 'human', value: count('approved', (i) => i.approval && i.approval.status === 'approved'), mode: o.project.approvalMode,
      rejected: count('rejected', (i) => i.approval && i.approval.status === 'rejected') },
    { id: 'apply', actor: 'core', value: count('committed', (i) => i.executionStatus === 'committed'), pending, tone: pending ? 'err' : '' },
    { id: 'model', actor: 'core', value: o.counts.nodes, edges: o.counts.edges, validation: o.validation.status,
      broken: o.broken ? o.broken.count : 0, tone: o.validation.status === 'passed' && !(o.broken && o.broken.count) ? '' : 'err' },
    // The figure is the registered file count alone; the Node coverage is in the line under it.
    { id: 'code', actor: 'ai', value: im.artifacts.files, units: im.artifacts.units, covered: im.coverage.withImplements,
      confirmed: im.coverage.withConfirmedImplements ?? im.coverage.withImplements, nodes: im.coverage.implementationNodes,
      tone: im.artifacts.files ? '' : 'idle' },
    // Test runs Core could not read (a broken record: testRuns is null) are "not checked", never "0 passing".
    runs === 'not_checked'
      ? { id: 'verify', actor: 'core', value: null, runs, drift: im.drift.status, tone: 'warn' }
      : { id: 'verify', actor: 'core', value: im.coverage.specsWithPassingRun, of: im.coverage.specNodes, runs, drift: im.drift.status,
        tone: im.drift.status === 'drift' ? 'warn' : im.artifacts.files ? '' : 'idle' },
  ];
}

// The /api/history page holds only the newest ChangeSets; its gui.counts carries the totals over all of them.
export function historyTotals(response) {
  return { ...response.result, counts: (response.gui && response.gui.counts) || null };
}

export const RECENT = 6; // ChangeSets the Apply stage lists (the newest of the history page it reads)

// The time a ChangeSet is listed under, in the Apply stage and in the overview's recent card alike:
// when it was recorded (createdAt, as `inspan log` and the History tab order them), not occurredAt.
export const changeTime = (change) => change.createdAt;

// A /api/bulk answer as the band's input: the payload, or none with `bulkFailed` when the read failed
// (an error, or a 200 `ledger_unreadable` that the loader of bulk.mjs turns into one).
const ledger = (bulk) => ({ bulk: bulk && !bulk.error ? bulk : null, bulkFailed: Boolean(bulk && bulk.error) });

const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

export class HarnessBand {
  // `onChange(changeSetId)` opens a recent ChangeSet of the Apply stage in Focus (#focus/change/<id>).
  constructor(root, { onChange = null } = {}) {
    this.root = root;
    this.onChange = onChange;
    this.stage = null;
    this.timers = [];
    this.loaded = null; // {overview, status, history} of the last show()
  }

  // The overview call already holds the overview and bulk results; status and history load here.
  // Either may fail: its stage then shows "—". The history page is only as long as the recent list
  // (the totals come in gui.counts), not 100 ChangeSets of a few hundred KB.
  async show({ overview, bulk = null }) {
    const [status, history] = await Promise.allSettled([api('/api/status'), api('/api/history', { params: { limit: RECENT } })]);
    const value = (settled) => (settled.status === 'fulfilled' ? settled.value.result : null);
    this.loaded = { overview, status: value(status), history: history.status === 'fulfilled' ? historyTotals(history.value) : null };
    this.render({ ...this.loaded, ...ledger(bulk) });
  }

  // /api/bulk answered after the band was drawn (a retry once the ledger is back): the same
  // figures again with the input stage filled in.
  setBulk(bulk) {
    if (this.loaded) this.render({ ...this.loaded, ...ledger(bulk) });
  }

  showError(error) {
    this.stop();
    clear(this.root, this.head(), errorBox(error));
  }

  head() {
    return h('h4', null, h('span', null, S.harness.title), h('span', { class: 'sub' }, S.harness.sub));
  }

  render({ overview, status, history, bulk, bulkFailed = false }) {
    this.stop();
    this.recent = history ? history.items : []; // the newest ChangeSets, as the history page lists them
    this.stages = harnessStages({ overview, status, history, bulk, bulkFailed });
    this.band = h('ol', { class: 'hband', 'aria-label': S.harness.title });
    this.box = h('div', { class: 'hdetail', role: 'region', 'aria-live': 'polite' });
    const items = [];
    this.stages.forEach((st, i) => {
      if (i) items.push(h('li', { class: 'harrow', 'aria-hidden': 'true' }, h('i')));
      const t = S.harness.stage[st.id];
      items.push(h('li', { class: 'hstage-li' }, h('button', { type: 'button', class: `hstage ${st.tone || ''}`, 'data-stage': st.id,
        'aria-pressed': 'false', onclick: () => this.pick(st.id) },
      h('span', { class: `actor ${st.actor}` }, S.harness.actor[st.actor]),
      h('b', null, t.name),
      h('span', { class: 'n' }, st.value === null ? '—' : String(st.value), st.of !== undefined && st.of !== null ? h('small', null, ` / ${st.of}`) : null),
      h('small', { class: 'hsub' }, t.sub(st)))));
    });
    this.band.replaceChildren(...items);
    clear(this.root, this.head(), this.band, this.box);
    if (this.stage && !this.stages.some((s) => s.id === this.stage)) this.stage = null;
    this.showStage(this.stage);
  }

  pick(id) {
    this.stage = this.stage === id ? null : id;
    this.showStage(this.stage);
    if (this.stage) this.pulse(this.stage);
  }

  // The stage and every stage after it light in turn: the path a change takes from there.
  pulse(id) {
    this.stop();
    const buttons = [...this.band.querySelectorAll('.hstage, .harrow')];
    for (const b of buttons) b.classList.remove('pulse');
    const from = buttons.findIndex((b) => b.dataset && b.dataset.stage === id);
    if (reduced()) return;
    buttons.slice(from).forEach((b, i) => this.timers.push(setTimeout(() => {
      b.classList.remove('pulse');
      void b.getBoundingClientRect(); // restart the animation
      b.classList.add('pulse');
    }, i * 140)));
  }

  stop() {
    for (const t of this.timers) clearTimeout(t);
    this.timers = [];
  }

  showStage(id) {
    for (const b of this.band.querySelectorAll('.hstage')) {
      const on = b.dataset.stage === id;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', String(on));
    }
    if (!id) {
      clear(this.box, h('p', { class: 'note' }, S.harness.stageHint),
        h('ul', { class: 'flegend' }, ['human', 'ai', 'core'].map((a) =>
          h('li', null, h('span', { class: `actor ${a}` }, S.harness.actor[a]), ' ', S.harness.actorNote[a]))));
      return;
    }
    const st = this.stages.find((s) => s.id === id);
    const t = S.harness.stage[id];
    const extra = id === 'apply' && this.recent.length
      ? h('div', { class: 'hrecent' }, h('small', null, S.harness.recentHint),
        h('ul', null, this.recent.slice(0, RECENT).map((c) => {
          const text = (c.trigger && (c.trigger.reason || c.trigger.targetId)) || c.changeSetId;
          return h('li', { title: text }, this.onChange
            ? h('button', { type: 'button', class: 'link', title: c.changeSetId, dataset: { change: c.changeSetId }, onclick: () => this.onChange(c.changeSetId) }, text)
            : h('span', null, text), h('small', null, ` · ${localTime(changeTime(c))}`));
        })))
      : null;
    clear(this.box,
      h('p', null, h('span', { class: `actor ${st.actor}` }, S.harness.actor[st.actor]), ' ', t.what),
      h('div', { class: 'hcmds' }, t.commands.map((c) => h('code', null, c))),
      st.tone === 'idle' ? h('p', { class: 'note' }, S.harness.idle) : null,
      extra);
  }
}
