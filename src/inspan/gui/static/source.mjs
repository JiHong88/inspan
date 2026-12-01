// The "Source" tab of a Node: the documents and sections it was written from, as
// `inspan bulk map` computed them; nothing here writes.
import { api } from './api.mjs';
import { errorBox, h } from './dom.mjs';
import { S } from './i18n.mjs';

// A section with no heading path is a whole-file section (code; `wholeFile` from the server) or a Markdown preamble,
// labelled as bulk map and briefs do.
export function heading(section) {
  if (section.headingPath.length) return section.headingPath.join(' / ');
  return section.wholeFile ? S.src.wholeFile : S.src.preamble;
}

// A section line with its current text folded under it; the text is fetched when first opened
// and a changed source file shows the refusal (SOURCE_CHANGED) instead of stale text.
export function sectionBlock(section, note) {
  const body = h('div', { class: 'srctext' });
  let loaded = false;
  const details = h('details', { class: 'srcsec' },
    h('summary', null, h('code', null, section.path), ' · ', h('span', null, heading(section)),
      note ? h('span', { class: 'note' }, ` · ${note}`) : null),
    body);
  details.addEventListener('toggle', async () => {
    if (!details.open || loaded) return;
    loaded = true;
    body.replaceChildren(h('div', { class: 'loading', role: 'status' }, S.status.loading));
    try {
      const payload = await api(`/api/bulk/sections/${encodeURIComponent(section.id)}`);
      body.replaceChildren(h('pre', { class: 'json', tabindex: '0' }, payload.result.text));
    } catch (error) {
      loaded = false;
      body.replaceChildren(errorBox(error));
    }
  });
  return details;
}

// A cited reference as written: `scan:<id> rest` shows the ID as code and the rest as text.
export function splitRef(ref) {
  const [head, ...rest] = String(ref).split(/\s+/);
  return { id: head, text: rest.join(' ') };
}

// References the writing operations cited that are not section IDs (Scanner Proposals cite
// `scan:<id>` inventory facts). Older servers send no `citedRefs`; then this is null.
function citedCard(refs, card, exact) {
  if (!refs || !refs.length) return null;
  return card(`${S.src.cited} ${refs.length}`, null, h('p', { class: 'note' }, exact ? S.src.citedAlso : S.src.citedNote),
    h('ul', { class: 'plain cited' }, refs.map((ref) => {
      const { id, text } = splitRef(ref);
      return h('li', null, h('code', null, id), text ? [' ', h('span', null, text)] : null);
    })));
}

// The Source tab body for one Node.
export function renderSource(payload, { card }) {
  const r = payload.result;
  if (!r) return h('p', { class: 'note' }, S.src.noLedger);
  const cited = r.citedRefs || [];
  if (!r.known) {
    return [card(S.tabs.source, payload.gui.cli, h('p', { class: 'note' }, S.src.unknown)), citedCard(cited, card, false)];
  }
  const parts = [];
  if (r.exact.length) {
    parts.push(card(`${S.src.exact} ${r.exact.length}`, payload.gui.cli,
      h('p', { class: 'note' }, S.src.exactNote),
      r.exact.map((section) => sectionBlock(section, S.src.changeSets(section.changeSetIds.length)))));
  }
  if (r.approx) {
    const a = r.approx;
    const facts = h('dl', { class: 'facts' },
      h('dt', null, S.src.batch), h('dd', null, h('code', null, a.batchId), ' · ', h('span', { class: `bstate ${a.state}` }, a.state)),
      h('dt', null, 'Proposal'), h('dd', null, h('code', null, a.proposalId || '-')),
      h('dt', null, 'ChangeSet'), h('dd', null, h('code', null, a.changeSetId || '-')),
      h('dt', null, S.src.files), h('dd', null, a.files.map((path) => h('code', { class: 'path' }, path))));
    parts.push(card(S.src.approx, r.exact.length ? null : payload.gui.cli,
      h('p', { class: 'note' }, cited.length ? S.src.approxNoteCited : S.src.approxNote), facts,
      a.bestSection ? [h('p', { class: 'note' }, S.src.bestNote(a.score)), sectionBlock(a.bestSection)] : h('p', { class: 'note' }, S.src.noBest)));
  }
  parts.push(citedCard(cited, card, r.exact.length > 0));
  if (r.questions.length) {
    parts.push(card(`${S.src.questions} ${r.questions.length}`, null,
      h('ul', { class: 'plain questions' }, r.questions.map((q) => h('li', null,
        h('code', null, q.id), ' ', h('span', { class: 'note' }, `${q.batchId}${q.blocking ? ` · ${S.src.blocking}` : ''}`),
        h('p', null, q.text)))),
      h('p', { class: 'note' }, S.src.answerNote)));
  }
  return parts;
}
