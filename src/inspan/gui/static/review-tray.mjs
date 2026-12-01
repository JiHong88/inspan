// The tray of the Review tab's screen (review.mjs ReviewScreen): the drafted decisions by kind, the note
// of the selected decision, [Clear draft], what a refused request said, the batch the next [Prepare batch]
// replaces, and the fold of a narrow window. Methods of the screen: review.mjs puts them on its prototype.
import { clear, h } from './dom.mjs';
import { S, errorMessage } from './i18n.mjs';
import { changedLines, cycleWay, defersState, draftParts, noteFitAt, prepareState, refusalWords } from './review-batch.mjs';
import { LIST_CAP, LIST_FOLD, NOTE_MAX, adrift, draftCounts, edgeName } from './review-rules.mjs';

export class ReviewTray {
  // --- the tray ---------------------------------------------------------------------------------------
  // The drafted decisions that are not sent as they are, each kind listed apart in the tray: `gone` (the
  // Edge left the list the decision was made in), `held` (a batch other than the one being replaced holds
  // the Edge) and `changed` (the Edge has another revision than the viewer saw: "check again").
  apart() {
    const parts = { gone: [], held: [], changed: [] };
    for (const entry of this.draft.values()) {
      const state = this.standing(entry.edgeId);
      if (parts[state]) parts[state].push(entry);
    }
    return parts;
  }

  // Whether a part of the tray says something else than when it was last drawn (what it says now is
  // remembered). A part is built anew only then: the controls of the tray are the same elements from one
  // redraw to the next, so a press that began on one of them (the pointer went down) still ends on it
  // (the pointer comes up) when an answer of the server redrew the tray between the two.
  says(part, what) {
    const sign = JSON.stringify(what);
    if (this.signs.get(part) === sign) return false;
    this.signs.set(part, sign);
    return true;
  }

  drawTray() {
    const { gone, held, changed } = this.apart();
    const counts = draftCounts(this.draft, new Set([...gone, ...held].map((entry) => entry.edgeId)));
    const entries = this.draft.size;
    const standing = counts.total; // the decisions that still stand: the others are listed apart, above the counts
    // While decisions wait here: they are in this browser only, under this address (docs/gui.md). The
    // notice and the counts speak of the same decisions.
    const notice = !standing ? '' : this.saved ? S.review.draftNotice(standing, this.nav.port() || '')
      : this.stale ? S.review.draftStale(standing) : S.review.draftUnsaved(standing);
    this.noticeBox.hidden = !standing;
    if (this.noticeBox.textContent !== notice) this.noticeBox.textContent = notice;
    this.noticeBox.classList.toggle('unsaved', Boolean(standing) && !this.saved);
    if (this.says('counts', [counts, changed.length, entries])) {
      clear(this.countsBox, standing ? [
        ['confirm', 'reject', 'defer', 'reopen', 'undefer'].filter((kind) => counts[kind] || !['reopen', 'undefer'].includes(kind)).map((kind) =>
          h('span', { class: `rv-count rv-count-${kind}`, dataset: { kind } }, `${S.review.decision[kind]} ${counts[kind]}`)),
        changed.length ? h('span', { class: 'badge warn plain rv-tocheck' }, S.review.toCheck(changed.length)) : null,
      ] : h('span', { class: 'note' }, entries ? S.review.draftOnlyGone : S.review.draftNone));
    }
    // The two buttons that send: each is on when it has something to send that the server would take,
    // and says beside it what it sends or why it is off. While one request is on its way neither sends
    // another; they stay where they are (aria-disabled, not `disabled`, which would drop the keyboard).
    const sender = [this.prepare, this.saveDefers].find((button) => button === document.activeElement) || null;
    const parts = draftParts(this.draft, this.stands);
    const batch = prepareState({ edit: this.edit, summary: this.summary, parts, posting: this.posting });
    const defers = defersState({ edit: this.edit, parts, posting: this.posting });
    for (const [button, state, sending, label] of [[this.prepare, batch, this.posting === 'prepare', this.posting === 'prepare' ? S.review.preparing : S.review.prepare],
      [this.saveDefers, defers, this.posting === 'defers', this.posting === 'defers' ? S.review.savingDefers : S.review.saveDefers(defers.count)]]) {
      button.disabled = state.off;
      if (button.textContent !== label) button.textContent = label;
      for (const [name, on] of [['aria-disabled', state.busy], ['aria-busy', sending]]) {
        if (on) button.setAttribute(name, 'true');
        else button.removeAttribute(name);
      }
    }
    // No answer came to the request and the work folder is being read again: the button's line says so.
    const reading = this.checking ? S.review.refused.lost.reading : null;
    this.prepareWhy.textContent = reading && this.posting === 'prepare' ? reading : batch.why;
    this.defersWhy.textContent = reading && this.posting === 'defers' ? reading : defers.why;
    const max = this.summary ? this.summary.batchMax : null;
    const over = Number.isInteger(max) && counts.batch > max;
    this.limitNote.hidden = !over;
    this.limitNote.textContent = over ? S.review.overLimit(counts.batch, max) : '';
    this.drawBlocked();
    this.drawReplace();
    this.drawSent();
    // The lists of the decisions that are not sent. An Edge the refusal on screen names is listed there.
    const named = this.refused ? new Set([...this.refused.blocked.keys()]) : new Set();
    const word = (entry) => S.review.decision[entry.decision] || entry.decision;
    this.trayList(this.heldBox, 'held', { title: S.review.held, note: S.review.heldNote, items: held.filter((entry) => !named.has(entry.edgeId)), removable: true,
      key: (entry) => [entry.edgeId, entry.decision, entry.from, entry.to, this.heldBy.get(entry.edgeId)],
      line: (entry) => {
        const holder = this.heldBy.get(entry.edgeId);
        return [this.entryName(entry), ' · ', word(entry), ' · ',
          holder.decision === entry.decision ? S.review.heldSame : S.review.heldIn(S.review.batch.states[holder.state] || holder.state), ' ', this.batchLink(holder.id, '-1')];
      } });
    this.trayList(this.checkBox, 'check', { title: S.review.toCheck, note: S.review.toCheckNote, items: changed, removable: true,
      key: (entry) => [entry.edgeId, entry.decision, entry.revision, entry.from, entry.to, this.known.get(entry.edgeId)],
      line: (entry) => {
        const now = this.known.get(entry.edgeId);
        return [this.entryName(entry), ' · ', word(entry), now ? [' · ', S.review.toCheckWhy(entry.revision, now.revision)] : null];
      } });
    this.trayList(this.goneBox, 'gone', { title: S.review.gone, note: S.review.goneNote, items: gone, removable: true,
      key: (entry) => [entry.edgeId, entry.decision, entry.note, entry.from, entry.to, this.scopeOf(entry)],
      line: (entry) => [this.entryName(entry), ' ', word(entry), entry.note ? h('span', { class: 'note' }, ` · ${entry.note}`) : null] });
    // What the check left to the server: never more than the decisions that are in the draft unjudged
    // (the viewer may have removed or cleared them since the check counted).
    this.skippedDrawn = this.skipped;
    const skipped = this.skipped ? Math.min(this.skipped, [...this.draft.keys()].filter((edgeId) => this.standing(edgeId) === undefined).length) : 0;
    this.skippedNote.hidden = !skipped;
    this.skippedNote.textContent = skipped ? S.review.unchecked(skipped) : '';
    this.drawRefused();
    // The button that had the keyboard is switched off now. (A browser still names it as the focused
    // control until its next frame, so this asks the button, not where the focus is.)
    if (sender && (sender.disabled || adrift())) this.landFocus();
    this.drawClear(entries);
    this.drawNote();
    this.drawFold();
  }

  // The summary says when no batch could be prepared on this model, and why.
  drawBlocked() {
    const blocked = this.summary && this.summary.canPrepare === false ? this.summary.prepareBlocked || {} : null;
    this.blockedBox.hidden = !blocked;
    if (!this.says('blocked', blocked)) return;
    if (!blocked) {
      clear(this.blockedBox);
      return;
    }
    const B = S.review.blocked;
    clear(this.blockedBox, h('strong', null, B.title), ' ',
      blocked.reason === 'invalid_model' ? B.invalid_model(blocked.errors ?? 0)
        : blocked.reason === 'confirmed_cycle' ? [B.confirmed_cycle, cycleWay({ nodeIds: blocked.nodeIds || [], nodeKeys: blocked.nodeKeys || [], edgeIds: blocked.edgeIds || [] })]
          : blocked.reason || '');
  }

  // One list of the tray: a title (`title(n)`), a note, and one line for each item (`line(item)`: what the
  // line shows; `key(item)`: what that depends on). It shows its first LIST_FOLD lines until "Show all N"
  // is pressed and LIST_CAP lines at most (what is over is counted), and scrolls in a region of its own
  // (app.css). `removable`: each line has [Remove], and the list one "Remove all N from the draft", which
  // removes what this list holds and nothing else. One line of the list is the stop for Tab; ↑/↓, Home and
  // End walk the lines (lineKeys). The list is built anew only when it shows something else; the
  // keyboard that stood on a line stays on the control that took its place: the same Edge's, else the
  // line at the same place, else what is left of the list, else where landFocus() says.
  trayList(box, name, { title = () => null, note = null, items = [], line = () => null, key = (item) => item, removable = false,
    removeLabel = S.review.remove, removeClass = '', cls = `rv-${name}list` } = {}) {
    const sign = `list:${name}`;
    const held = !box.hidden && box.contains(document.activeElement) ? document.activeElement : null;
    if (!items.length) {
      this.unfolded.delete(name);
      this.signs.delete(sign);
      if (!box.hidden) {
        box.hidden = true;
        clear(box);
      }
      if (held) this.landFocus();
      return;
    }
    const open = Boolean(this.unfolded.get(name));
    const shown = items.slice(0, open ? LIST_CAP : LIST_FOLD);
    if (!this.says(sign, [open, items.length, removable, shown.map(key)])) return;
    const controls = ['rv-rowlink', 'rv-batchlink', 'rv-remove', 'rv-showall', 'rv-removeall'];
    const line0 = held && held.closest ? held.closest('li') : null;
    const stood = held ? { edge: line0 ? line0.dataset.edge : null, at: line0 ? [...box.querySelectorAll('li')].indexOf(line0) : -1,
      control: controls.find((control) => held.classList.contains(control)) || null } : null;
    const lines = shown.map((item) => h('li', { dataset: { edge: item.edgeId } }, line(item),
      removable ? [' ', h('button', { type: 'button', class: `ghost small rv-remove ${removeClass}`.trim(), tabindex: '-1', onclick: () => this.dropEntry(item.edgeId) }, removeLabel)] : null));
    const more = items.length - shown.length;
    const tools = [
      items.length > LIST_FOLD ? h('button', { type: 'button', class: 'link rv-showall', 'aria-expanded': String(open), onclick: () => {
        this.unfolded.set(name, !open);
        this.drawTray();
      } }, open ? S.review.showFewer(LIST_FOLD) : S.review.showAll(items.length)) : null,
      removable && items.length > 1 ? h('button', { type: 'button', class: 'ghost small rv-removeall',
        onclick: () => this.dropEntries(items.map((item) => item.edgeId)) }, S.review.removeAll(items.length)) : null,
    ].filter(Boolean);
    const head = title(items.length);
    clear(box, head ? h('strong', { class: 'rv-listtitle' }, head) : null, note ? [' ', h('span', { class: 'note' }, note)] : null,
      h('ul', { class: `rv-traylines ${cls}${open ? ' open' : ''}`, onkeydown: (event) => this.lineKeys(event, lines) }, lines),
      open && more > 0 ? h('p', { class: 'note rv-listmore' }, S.review.listMore(more)) : null,
      tools.length ? h('div', { class: 'rv-listtools' }, tools) : null);
    box.hidden = false;
    const again = stood && stood.edge ? lines.find((item) => item.dataset.edge === stood.edge) || lines[Math.min(Math.max(stood.at, 0), lines.length - 1)] : null;
    this.lineStop(lines, again || lines[0]);
    if (!stood) return;
    const same = (within) => (stood.control ? within.querySelector(`button.${stood.control}`) : null);
    const next = (again ? same(again) || again.querySelector('button.rv-remove') || again.querySelector('button') : null)
      || same(box) || box.querySelector('button.rv-showall') || box.querySelector('button');
    if (next) next.focus();
    else this.landFocus();
  }

  // One line of a list is the stop for Tab: its controls can be reached, the other lines' by the arrow keys.
  lineStop(lines, current) {
    for (const item of lines) for (const button of item.querySelectorAll('button')) button.setAttribute('tabindex', item === current ? '0' : '-1');
  }

  // ↑/↓, Home and End walk the lines of a list of the tray, on the control of the same kind.
  lineKeys(event, lines) {
    const target = event.target;
    const index = lines.indexOf(target.closest ? target.closest('li') : null);
    const move = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: lines.length - 1 }[event.key];
    if (move === undefined || index < 0 || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const next = lines[Math.max(0, Math.min(lines.length - 1, move))];
    const control = ['rv-rowlink', 'rv-batchlink', 'rv-remove'].find((name) => target.classList.contains(name));
    const stop = (control && next.querySelector(`button.${control}`)) || next.querySelector('button');
    if (!stop) return;
    this.lineStop(lines, next);
    stop.focus();
  }

  // An Edge of the draft by name: the keys of its two Nodes as its row showed them, or its id for an entry
  // stored without them. The name is a link that opens the list the Edge is in with its row selected
  // (`scope`: that list; scopeOf() when none is given), when the page knows such a list.
  entryName(entry, scope = this.scopeOf(entry)) {
    const name = entry.from && entry.to ? h('span', { class: 'key' }, `${entry.from} → ${entry.to}`) : h('code', null, entry.edgeId);
    if (!scope) return h('span', { class: 'rv-rowname' }, name);
    return h('button', { type: 'button', class: 'link rv-rowlink', tabindex: '-1', title: S.review.openRow, onclick: () => this.openEdge(entry.edgeId, scope) }, name);
  }

  batchLink(id, tabindex = null) {
    return h('button', { type: 'button', class: 'link rv-batchlink', ...(tabindex === null ? {} : { tabindex }), title: S.review.batch.open,
      onclick: () => this.pick({ kind: 'batch', id }) }, h('code', null, id));
  }

  // "Clear draft" asks once more before it drops every decision. Its three buttons are built once and
  // shown or hidden: the first press arms the question whatever was redrawn between the pointer going
  // down and coming up. While a request is on its way nothing is cleared (its decisions are locked).
  drawClear(entries) {
    if (!entries) this.clearArmed = false;
    const armed = this.clearArmed;
    const lost = [this.clearButton, this.clearYes, this.clearNo].find((button) => button === document.activeElement) || null;
    this.clearButton.hidden = !entries || armed;
    for (const part of [this.clearAsk, this.clearYes, this.clearNo]) part.hidden = !entries || !armed;
    const ask = entries && armed ? S.review.clearAsk(entries) : '';
    if (this.clearAsk.textContent !== ask) this.clearAsk.textContent = ask;
    for (const button of [this.clearButton, this.clearYes]) {
      if (this.posting) button.setAttribute('aria-disabled', 'true');
      else button.removeAttribute('aria-disabled');
    }
    if (!lost || !lost.hidden) return;
    if (entries) (armed ? this.clearNo : this.clearButton).focus(); // the question was answered, or asked, by something else than a press
    else this.landFocus();
  }

  // [Clear draft] asks (the keyboard goes to "keep", the answer that changes nothing); "keep" takes the
  // question back (the keyboard returns to [Clear draft]).
  armClear(on) {
    if (on && (this.posting || !this.draft.size)) return;
    this.clearArmed = on;
    this.drawClear(this.draft.size);
    (on ? this.clearNo : this.clearButton).focus();
  }

  clearDraft() {
    if (this.posting || !this.clearArmed) return;
    this.draft.clear();
    this.notes.clear(); // everything was dropped on purpose: no note comes back
    this.refused = null;
    this.clearArmed = false;
    this.keep();
    for (const drawn of this.rows.values()) drawn.update();
    if (this.shown) this.shown.update();
    this.drawTray(); // the button that was pressed is gone with the draft: drawClear hands the keyboard on
  }

  // [Remove] of a line of the tray. A decision whose request is on its way stays.
  dropEntry(edgeId) {
    if (this.sending.has(edgeId) || !this.draft.has(edgeId)) return;
    this.draft.delete(edgeId);
    this.unblock(edgeId);
    const ended = this.keep();
    this.refreshEdge(edgeId); // the list hands the keyboard on from the [Remove] that went with its line (trayList)
    if (ended) this.replaceEnded();
  }

  // "Remove all N from the draft" of one list of the tray: what that list holds, and nothing else. The
  // toast says how many decisions went.
  dropEntries(edgeIds) {
    let taken = 0;
    for (const edgeId of edgeIds) {
      if (this.sending.has(edgeId) || !this.draft.delete(edgeId)) continue;
      this.unblock(edgeId);
      taken += 1;
    }
    if (!taken) return;
    const ended = this.keep();
    for (const drawn of this.rows.values()) drawn.update();
    if (this.shown) this.shown.update();
    this.drawTray();
    this.toast(S.review.removedAll(taken), 'info');
    if (ended) this.toast(S.review.replaceEnded, 'info');
  }

  // Where the keyboard goes when the control that had it is gone or switched off: to what a refusal
  // says, else to the selected row, else to the centre.
  landFocus() {
    const drawn = this.rows.get(this.selected);
    (!this.refusedBox.hidden ? this.refusedBox : drawn ? drawn.open : this.centerPane).focus();
  }

  // The note of the selected row's decision. A row without a decision has none to write to, and neither
  // has one whose decision is not sent (its Edge left the list, or a batch holds it). While the request
  // that carries the decision is on its way the note cannot be changed: the field is read-only (not
  // switched off: it may have the keyboard) and the line under it says why. That line also says what was
  // taken from the text last put into the field (noteTyped).
  // A field that has the keyboard is not switched off either when its row or its decision goes (another
  // window prepared, recorded or took back the decision, a batch holds its Edge now, the list was read
  // again without its row): somebody may be typing in it, and every place the keyboard could be handed
  // to reads keys (a row: C, R and D; the list: the arrow keys, which lead to a row). The field stays
  // where it is, empty and read-only, until the keyboard leaves it (`noteParked`; the blur switches it
  // off), and a toast says why. Only a card that takes the place of the list takes the keyboard: nothing
  // on a card reads a letter.
  drawNote() {
    const drawn = this.selected ? this.rows.get(this.selected) : null;
    const entry = drawn ? this.draft.get(this.selected) : null;
    const usable = Boolean(entry) && !['gone', 'held'].includes(this.standing(this.selected));
    const locked = usable && this.sending.has(this.selected);
    const text = usable ? entry.note : '';
    const held = document.activeElement === this.noteField;
    // The field's text belongs to one Edge. When the field is given to another one (or to none) while a
    // syllable is open, the field is written all the same, and what the syllable ends as is not stored
    // (noteEnded): it was typed for the Edge the field had before.
    const owner = usable ? this.selected : null;
    const named = this.noteOwner; // the Edge whose note the field was before this drawing
    if (owner !== this.noteOwner) {
      if (this.composingNote) this.noteMoved = true;
      this.composingNote = false;
      this.noteOwner = owner;
    }
    if (held && !usable && this.scope.kind === 'batch') this.landFocus(); // a card took the place of the list
    const parked = !usable && document.activeElement === this.noteField;
    // The toast is for a decision that went under the caret: the field was the note of the selected row
    // until now. Not for another row the person picked, and not a second time while the field stays
    // read-only (when the row went, drawList says so).
    if (parked && named && named === this.selected) this.toast(S.review.noteOff, 'info');
    this.noteParked = parked;
    this.noteField.disabled = !usable && !parked;
    if (locked || parked) this.noteField.setAttribute('readonly', '');
    else this.noteField.removeAttribute('readonly');
    this.tray.classList.toggle('no-note', !usable && !parked); // a narrow window gives the room to the list
    if (this.noteField.value !== text && !(this.composingNote && held && usable)) this.noteField.value = text; // (not under a syllable that is being put together)
    this.noteField.setAttribute('placeholder', usable ? '' : drawn ? S.review.noteHint : S.review.noteNone);
    this.noteLabel.textContent = drawn ? S.review.noteFor(edgeName(drawn.row)) : S.review.note;
    this.noteCount.textContent = usable ? S.review.noteCount(Array.from(text).length, NOTE_MAX) : '';
    const fitted = usable && this.noteFitted && this.noteFitted.edgeId === this.selected ? this.noteFitted : null;
    const said = locked ? S.review.sendingRow[this.posting === 'defers' ? 'defers' : 'prepare'] : fitted ? S.review.noteFitted(fitted.removed, fitted.cut, NOTE_MAX) : '';
    if (this.noteSaid.textContent !== said) this.noteSaid.textContent = said;
  }

  // Text was put into the note field (typed, pasted, dropped). The note is what a note can hold of it
  // (review-batch.mjs noteFitAt): what a note cannot hold is taken out, and what does not fit is taken
  // out where it was put in, with the caret left where the person is typing; what the note held before
  // is never cut by typing in its middle. The line under the field says what was taken. While an IME is
  // putting a syllable together the field is left alone (a text that fits is the note meanwhile; one that
  // does not is fitted when the syllable is done). A note the server refused is not that note any more
  // once it is changed: the refusal goes.
  noteTyped(event = null) {
    // A syllable under which the field was given to another Edge may end without a word (a browser ends
    // it when the page writes the field, and the keyboard may stay in the field all the while): text
    // that is put in outside a syllable says that it is over, and is the note of the Edge the field
    // names now. What that syllable itself still brings (its inputs, its end) is not stored (noteEnded).
    if (this.noteMoved && event && !event.isComposing) this.noteMoved = false;
    const edgeId = this.selected;
    const entry = edgeId ? this.draft.get(edgeId) : null;
    if (!entry || this.noteMoved || this.noteOwner !== edgeId) return; // (a text that is not this Edge's is never stored as its note)
    const field = this.noteField;
    if (this.sending.has(edgeId)) { // the note is on its way with its decision: it stays as it was sent
      if (field.value !== entry.note) field.value = entry.note;
      return;
    }
    const fit = noteFitAt(field.value, field.selectionEnd);
    if (fit.text !== field.value) {
      if (this.composingNote || (event && event.isComposing)) return;
      field.value = fit.text;
      if (typeof field.setSelectionRange === 'function') field.setSelectionRange(fit.caret, fit.caret);
    }
    entry.note = fit.text;
    this.noteFitted = fit.removed || fit.cut ? { edgeId, removed: fit.removed, cut: fit.cut } : null;
    this.noteSaid.textContent = this.noteFitted ? S.review.noteFitted(fit.removed, fit.cut, NOTE_MAX) : '';
    const refusedNote = Boolean(this.refused) && this.refused.noteOf === edgeId;
    if (refusedNote) this.refused = null;
    const saved = this.saved;
    this.keep();
    this.noteCount.textContent = S.review.noteCount(Array.from(fit.text).length, NOTE_MAX);
    if (refusedNote) this.refreshEdge(edgeId);
    else if (saved !== this.saved) this.drawTray();
  }

  // A syllable ended in the note field, or the field lost the keyboard. The note is fitted now (noteTyped).
  // When the field was given to another Edge while the syllable was open, what the browser left in the
  // field belongs to no note: the field is written again from the note of the Edge it has now.
  noteEnded() {
    if (!this.noteMoved) {
      this.noteTyped();
      return;
    }
    this.noteMoved = false;
    const entry = this.noteOwner ? this.draft.get(this.noteOwner) : null;
    const text = entry ? entry.note : '';
    if (this.noteField.value !== text) this.noteField.value = text;
  }

  // --- what a refused request said ----------------------------------------------------------------------
  // The last [Prepare batch] or [Save defers] that was refused or not answered, in the tray, directly
  // above the buttons: what happened, why in words, every Edge it named with its reason (as on its row)
  // and the server's own message.
  drawRefused() {
    const refused = this.refused;
    const held = !this.refusedBox.hidden && this.refusedBox.contains(document.activeElement);
    this.refusedBox.hidden = !refused;
    // The Edges whose decision is still in the draft as it was sent; one that was changed since is not listed.
    const blocked = refused ? [...refused.blocked].filter(([edgeId]) => this.draft.has(edgeId)).map(([edgeId, items]) => ({ edgeId, entry: this.draft.get(edgeId), items })) : [];
    const noted = refused && refused.noteOf && this.draft.has(refused.noteOf) ? [{ edgeId: refused.noteOf, entry: this.draft.get(refused.noteOf), items: null }] : [];
    const stale = refused ? refused.stale.map((item) => ({ edgeId: item.targetId, entry: this.draft.get(item.targetId) || { edgeId: item.targetId }, item })) : [];
    if (this.says('refused', refused ? [refused.kind, refused.code, refused.message, refused.words || null, blocked.length, refused.recorded, refused.left ?? null,
      refused.cycle, refused.folder, refused.written, refused.files, refused.limit, refused.state, refused.sessionId, refused.changed ?? null, refused.other || null] : null)) {
      clear(this.refusedHead, refused ? this.refusalHead(refused, blocked.length) : null);
      clear(this.refusedSaid, refused ? this.refusalSaid(refused) : null);
    }
    const F = S.review.refused;
    this.trayList(this.refusedList, 'refused', { items: [...blocked, ...noted], removable: true, removeLabel: F.remove, removeClass: 'rv-unblock', cls: 'rv-refusedlist',
      key: ({ entry, items }) => [entry.edgeId, entry.decision, entry.from, entry.to, items, this.scopeOf(entry)],
      line: ({ entry, items }) => [this.entryName(entry), ': ', items ? this.blockedLine(items, { tabindex: '-1' }) : S.review.noteRefusedRow] });
    this.trayList(this.staleList, 'stale', { items: stale, cls: 'rv-refusedlist rv-stale',
      key: ({ entry, item }) => [entry.edgeId, entry.from, entry.to, item],
      line: ({ entry, item }) => [this.entryName(entry), ' ', F.stale(Number.isInteger(item.currentRevision) ? item.currentRevision : 0),
        item.changedBy && item.changedBy.changeSetId ? [' · ', F.staleBy, ' ', h('code', null, item.changedBy.changeSetId)] : null] });
    if (held && !refused) this.landFocus(); // the refusal that had the keyboard is gone
  }

  // The head of a refusal: what was not done, and why. `named`: how many Edges it names that are still
  // in the draft as they were sent. A request that was not answered has its own head: nothing says that
  // it was not carried out.
  refusalHead(refused, named = refused.blocked.size) {
    const F = S.review.refused;
    const lost = refused.code === 'LOST' || refused.code === 'UNREACHABLE';
    // (Requests of the same press that were answered before this one recorded their items: not "nothing was recorded".)
    const lines = [h('strong', { class: 'rv-refusedtitle' }, lost ? F.lost.title : refused.recorded ? F.title.defersPart : F.title[refused.kind])];
    if (refused.code === 'REVIEW_BLOCKED') {
      if (refused.cycle) lines.push(' ', h('span', { class: 'rv-wholecycle' }, F.wholeCycle, cycleWay(refused.cycle)));
      if (named) lines.push(' ', h('span', { class: 'rv-refusedwhy' }, F.blocked[refused.kind === 'defers' ? 'defers' : 'prepare'](named)));
    } else {
      lines.push(' ', h('span', { class: 'rv-refusedwhy' }, refused.words || refusalWords(refused, S, errorMessage)));
      // Where the write failed, and what is there now (nothing, when no file is named).
      if (refused.code === 'WORK_WRITE_FAILED') {
        lines.push(' ', h('span', { class: 'rv-written' }, refused.folder ? h('code', { class: 'path' }, refused.folder) : null,
          refused.written.length ? [' ', F.written(refused.written.length), refused.written.map((name) => [' ', h('code', null, String(name))])] : null));
      }
      if (refused.code === 'DEFERS_FULL' && refused.folder) lines.push(' ', h('code', { class: 'path rv-fullfolder' }, refused.folder));
      if (refused.code === 'REPLACING') lines.push(' ', this.batchLink(refused.sessionId)); // the card of the batch that is being replaced
      if (refused.other) lines.push(' ', this.batchLink(refused.other.id)); // the batch that holds what was sent with other notes
    }
    if (refused.recorded) lines.push(' ', h('span', { class: 'rv-recorded' }, S.review.defersPart(refused.recorded, refused.left ?? 0)));
    return lines;
  }

  // The server's own message under the words, when it sent one.
  refusalSaid(refused) {
    const F = S.review.refused;
    return refused.message ? h('div', { class: 'note rv-said' }, F.said, ' ', h('code', null, refused.code), ' ', refused.message) : null;
  }

  // The batch the next [Prepare batch] replaces: a link to it and to its rows in "In batches", where each
  // decision put back can be changed or taken back; how many of them were taken back; and the decisions
  // [Prepare again] left out of the tray because their Edge changed (stored with the draft: `leftOut`).
  drawReplace() {
    const replaces = this.replaces;
    const held = !this.replaceBox.hidden && this.replaceBox.contains(document.activeElement) ? document.activeElement : null;
    this.replaceBox.hidden = !replaces;
    const taken = replaces ? replaces.edgeIds.filter((edgeId) => !this.draft.has(edgeId)).length : 0;
    if (this.says('replace', replaces ? [replaces.id, taken] : null)) {
      const stood = held && this.replaceHead.contains(held) ? ['rv-batchlink', 'rv-replacerows', 'rv-keepbatch'].find((name) => held.classList.contains(name)) : null;
      clear(this.replaceHead, replaces ? [
        h('span', null, S.review.replaceNote), ' ', this.batchLink(replaces.id), ' ',
        h('button', { type: 'button', class: 'link rv-replacerows', title: S.review.replaceRowsTitle, onclick: () => this.pick({ kind: 'view', view: 'batched' }) }, S.review.replaceRows), ' ',
        h('button', { type: 'button', class: 'ghost small rv-keepbatch', title: S.review.replaceKeepTitle, onclick: () => this.keepBatch() }, S.review.replaceKeep),
        taken ? h('p', { class: 'rv-takenback' }, S.review.takenBack(taken)) : null,
      ] : null);
      const next = stood ? this.replaceHead.querySelector(`button.${stood}`) : null;
      if (next) next.focus();
    }
    const batched = { kind: 'view', view: 'batched' }; // a decision that was left out is still held by the batch
    this.trayList(this.againList, 'again', { title: S.review.again, note: S.review.againNote, items: replaces ? replaces.leftOut : [],
      key: (item) => item,
      line: (item) => [this.entryName(item, batched), ' · ', S.review.decision[item.decision] || item.decision, ' · ',
        item.why === 'changed' ? S.review.againWhy.changed(item.revision, item.currentRevision) : S.review.againWhy.gone] });
    if (held && !replaces) this.landFocus();
  }

  // The defers another window changed while [Save defers] was recording them: the record holds what was
  // sent. Said once, until the viewer has read it.
  drawSent() {
    const changed = this.sentChanged;
    const held = !this.sentBox.hidden && this.sentBox.contains(document.activeElement);
    this.sentBox.hidden = !changed;
    if (!this.says('sent', changed)) return;
    clear(this.sentBox, changed ? [changedLines(changed, 'defers'), ' ',
      h('button', { type: 'button', class: 'ghost small rv-changedok', onclick: () => {
        this.sentChanged = null;
        this.drawTray();
      } }, S.review.changedAfter.dismiss)] : null);
    if (held) this.landFocus();
  }

  // A narrow window has little room above the tray. While the list on screen has no row that can be
  // decided (the batches and what they hold, a card) the notes and lists of the tray fold away and its
  // counts and buttons stay; a button unfolds them. A refusal keeps the tray open: it is what the viewer
  // has to read. (app.css folds only under the narrow breakpoint; a wide window shows everything.)
  drawFold() {
    const decidable = [...this.rows.values()].some((drawn) => drawn.group.buttons.length > 0);
    const notes = [this.noticeBox, this.blockedBox, this.limitNote, this.replaceBox, this.sentBox, this.heldBox, this.checkBox, this.goneBox, this.skippedNote]
      .filter((box) => !box.hidden).length;
    const foldable = !decidable && !this.refused && notes > 0;
    if (!foldable) this.trayOpen = false;
    this.tray.classList.toggle('foldable', foldable);
    this.tray.classList.toggle('folded', foldable && !this.trayOpen);
    const held = document.activeElement === this.unfold; // asked before the button is hidden
    this.unfold.hidden = !foldable;
    this.unfold.setAttribute('aria-expanded', String(foldable && this.trayOpen));
    const label = foldable ? S.review.trayNotes(notes) : '';
    if (this.unfold.textContent !== label) this.unfold.textContent = label;
    if (held && !foldable) this.landFocus(); // the button that had the keyboard is gone
  }
}
