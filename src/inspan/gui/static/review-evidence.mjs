// The evidence of the Review tab's screen (review.mjs ReviewScreen): the selected Edge's answer of
// GET /api/review/edges/{id}, asked once the cursor rests on its row and kept per reading of the model, drawn
// in the details panel's edit slot. Methods of the screen: review.mjs puts them on its prototype.
import { latest } from './api.mjs';
import { card, clear, errorBox, h, localTime } from './dom.mjs';
import { renderContent } from './content.mjs';
import { S, errorMessage } from './i18n.mjs';
import { sectionBlock, splitRef } from './source.mjs';
import { EVIDENCE_KEPT, EVIDENCE_REST_MS, layerPill } from './review-rules.mjs';

export class ReviewEvidence {
  // --- evidence ---------------------------------------------------------------------------------------
  evidenceHead() {
    return h('div', { class: 'rv-evhead' }, h('h3', null, S.review.evidence),
      h('button', { type: 'button', class: 'ghost small rv-back', onclick: () => this.leaveEvidence() }, S.review.back));
  }

  drawEvidenceEmpty() {
    this.shown = null;
    this.evidenceFor = null;
    clear(this.evidenceBox, this.evidenceHead(), h('p', { class: 'empty' }, S.review.evidenceEmpty));
  }

  wantEvidence(now) {
    this.timers.clear(this.rest);
    this.rest = null;
    const edgeId = this.selected;
    if (!edgeId) return this.drawEvidenceEmpty();
    const hit = this.evidence.get(edgeId);
    if (hit) return this.drawEvidence(hit);
    this.shown = null;
    this.evidenceFor = null;
    clear(this.evidenceBox, this.evidenceHead(), this.loading());
    if (now) return this.readEvidence(edgeId);
    this.rest = this.timers.set(() => {
      this.rest = null;
      this.readEvidence(edgeId);
    }, EVIDENCE_REST_MS);
    return undefined;
  }

  keepEvidence(edgeId, payload) {
    this.evidence.delete(edgeId);
    this.evidence.set(edgeId, payload);
    if (this.evidence.size > EVIDENCE_KEPT) this.evidence.delete(this.evidence.keys().next().value);
  }

  // An answer is shown only for the row that is still selected, in the same reading of the model,
  // with this tab on screen. Any other is dropped (a row selected again asks again).
  async readEvidence(edgeId) {
    const gen = this.generation;
    const wanted = () => gen === this.generation && this.selected === edgeId && this.isOpen();
    this.evidenceAsking = edgeId;
    let payload;
    try {
      payload = await this.request(`/api/review/edges/${encodeURIComponent(edgeId)}`, { signal: latest('review-evidence') });
    } catch (error) {
      if (this.evidenceAsking === edgeId) this.evidenceAsking = null;
      if (error.code === 'ABORTED' || !wanted()) return;
      this.shown = null;
      this.evidenceFor = edgeId;
      const retry = this.retryButton(() => {
        if (this.selected !== edgeId) return;
        this.handOn(retry, this.evidenceBox);
        this.wantEvidence(true);
      });
      clear(this.evidenceBox, this.evidenceHead(), errorBox(error), retry);
      this.onFailure(error);
      return;
    }
    if (this.evidenceAsking === edgeId) this.evidenceAsking = null;
    if (gen === this.generation) {
      this.keepEvidence(edgeId, payload);
      this.noteEdge(payload.result.edge);
    }
    if (wanted()) this.drawEvidence(payload);
  }

  drawEvidence(payload) {
    const { edge, changeSet, evidence } = payload.result;
    const cli = (payload.gui && payload.gui.cli) || {};
    const view = this.page ? this.page.result.view : 'queue';
    const sendingLine = h('p', { class: 'rv-sending', id: 'rv-evsending', role: 'status', hidden: true });
    const group = this.decideGroup(edge, view, { said: sendingLine.id, fallback: () => this.evidenceBox });
    group.tab = '0';
    const flags = h('div', { class: 'rv-flags' });
    const reverse = edge.reverse ? h('div', { class: 'rv-reverse' }) : null;
    const update = () => {
      group.update();
      clear(flags, this.flags(edge));
      if (reverse) clear(reverse, this.reverseLine(edge));
      const sending = this.sending.has(edge.id);
      sendingLine.hidden = !sending;
      sendingLine.textContent = sending ? S.review.sendingRow[this.posting === 'defers' ? 'defers' : 'prepare'] : '';
    };
    this.shown = { edge, update };
    this.evidenceFor = edge.id;
    clear(this.evidenceBox, this.evidenceHead(),
      h('div', { class: 'meta rv-evedge' }, h('code', { class: 'hash' }, edge.id), h('code', null, edge.type),
        h('span', { class: `st st-${edge.status}` }, edge.status), h('span', null, S.revisionShort(edge.revision)),
        edge.origin ? h('span', null, S.review.origin(edge.origin)) : null),
      group.el, sendingLine, flags,
      edge.closesCycle ? h('p', { class: 'rv-closesnote', role: 'note' },
        edge.status === 'confirmed' ? S.review.closesCycleOn : S.review.closesCycleNote(edge.from.key, edge.to.key)) : null,
      reverse,
      this.nodeCard(S.review.from, edge.from), this.nodeCard(S.review.to, edge.to),
      card({ title: S.review.reason, command: cli.history, onCopied: this.toast },
        edge.reason ? h('p', { class: 'rv-fullreason' }, edge.reason) : h('p', { class: 'note' }, S.review.noReason)),
      this.changeSetCard(changeSet, cli.changeSet),
      this.sectionsCard(evidence || {}));
    update();
  }

  // One end of the Edge: what it is, its summary, and its content folded (drawn when first opened).
  nodeCard(label, node) {
    const body = h('div', { class: 'rv-contentbody' });
    const has = node.content && typeof node.content === 'object' && Object.keys(node.content).length > 0;
    const content = has ? h('details', { class: 'rv-content' }, h('summary', null, S.content), body) : null;
    if (content) {
      content.addEventListener('toggle', () => {
        if (content.open && !body.childElementCount) clear(body, renderContent(node.content));
      });
    }
    return h('section', { class: 'card rv-nodecard' },
      h('h4', null, h('span', null, label), layerPill(node.layer), h('code', null, node.key),
        h('span', { class: 'sub' }, [node.type, node.lifecycle, S.revisionShort(node.revision)].filter(Boolean).join(' · '))),
      h('div', { class: 'body' }, h('p', { class: 'rv-nodetitle' }, node.title),
        node.summary ? h('p', { class: 'summary' }, node.summary) : null, content,
        h('button', { type: 'button', class: 'link rv-openflow', onclick: () => this.openNode(node.id) }, S.review.openFlow)));
  }

  changeSetCard(changeSet, command) {
    if (!changeSet) return card({ title: S.review.changeSet }, h('p', { class: 'note' }, S.review.noChangeSet));
    const applied = Boolean(changeSet.appliedAt);
    return card({ title: S.review.changeSet, command, onCopied: this.toast },
      h('dl', { class: 'facts' },
        h('dt', null, 'ChangeSet'), h('dd', null, h('code', null, changeSet.id)),
        changeSet.summary ? [h('dt', null, S.review.changeSummary), h('dd', null, changeSet.summary)] : null,
        h('dt', null, applied ? S.review.applied : S.review.created), h('dd', null, localTime(applied ? changeSet.appliedAt : changeSet.createdAt)),
        changeSet.operationId ? [h('dt', null, S.review.operation), h('dd', null, h('code', null, changeSet.operationId))] : null));
  }

  // The sections the creating operation cites. A file held as one section (code) is its path and
  // the names of its units, never its text; a document section opens like one in the Source tab.
  // Sections that only stand in for a missing citation are marked as a fallback.
  sectionsCard(evidence) {
    const sections = evidence.sections || [];
    const unresolved = evidence.unresolved || [];
    const total = evidence.sectionTotal ?? sections.length;
    return h('section', { class: `card rv-sections${evidence.fallback ? ' fallback' : ''}` },
      h('h4', null, h('span', null, `${S.review.sections} ${total}`),
        evidence.fallback ? h('span', { class: 'badge warn plain rv-fallback' }, S.review.fallback) : null),
      h('div', { class: 'body' },
        evidence.fallback ? h('p', { class: 'note strong rv-fallbacknote' }, S.review.fallbackNote(evidence.batchId || '')) : null,
        evidence.ledger === false ? h('p', { class: 'note' }, S.review.noLedger) : null,
        evidence.error ? h('p', { class: 'note strong rv-everror', dataset: { code: evidence.error.code || '' } },
          S.review.evidenceError(errorMessage(evidence.error.code, evidence.error.message))) : null,
        sections.map((section) => (section.wholeFile ? this.fileLine(section) : sectionBlock(section))),
        total > sections.length ? h('p', { class: 'note' }, S.review.sectionsMore(total - sections.length)) : null,
        !sections.length && !unresolved.length ? h('p', { class: 'note' }, S.review.sectionsNone) : null,
        unresolved.length ? [h('h5', null, `${S.review.unresolved} ${unresolved.length}`), h('ul', { class: 'plain cited' }, unresolved.map((ref) => {
          const { id, text } = splitRef(ref);
          return h('li', null, h('code', null, id), text ? [' ', h('span', null, text)] : null);
        }))] : null));
  }

  fileLine(section) {
    const units = section.units || [];
    const more = (section.unitTotal || 0) - units.length;
    return h('div', { class: 'rv-file' }, h('code', { class: 'path' }, section.path),
      h('div', { class: 'meta' }, units.map((name) => h('code', { class: 'rv-unit' }, name)),
        more > 0 ? h('span', { class: 'note' }, S.review.unitsMore(more)) : null,
        section.artifactId ? null : h('span', { class: 'pill' }, S.unregistered)));
  }
}
