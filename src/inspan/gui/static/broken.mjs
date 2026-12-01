// Broken model records (not valid JSON, failing their schema, or sharing an id or Node key) as the
// server lists them: /api/project result.broken and /api/overview result.broken. Pure helpers only;
// the GUI shows these records and never repairs them.
// It shows the `inspan repair` commands the server derives (gui.repair) as text to copy and run.

// The name a broken record goes by: its readable key, else its id (the file stem when unreadable).
export function brokenName(entry) {
  return (entry.hint && entry.hint.key) || entry.id;
}

// What a broken record is called in its header. A Node or View has a title; an Edge and an Artifact
// have none, so an Edge is named by its ends ("ARC-005 → DOM-026": Node keys where the server sent
// their labels, else the ids) and an Artifact by its file path. null when nothing readable names it.
export function brokenTitle(entry, neighbors = {}) {
  const hint = entry.hint || {};
  if (typeof hint.title === 'string' && hint.title) return hint.title;
  const end = (id) => (typeof id === 'string' && id ? (neighbors && neighbors[id] ? neighbors[id].key : id) : '?');
  if (entry.entity === 'edge' && (hint.from || hint.to)) return `${end(hint.from)} → ${end(hint.to)}`;
  if (entry.entity === 'artifact' && typeof hint.path === 'string' && hint.path) return hint.path;
  return null;
}

// "pointer: message" of the first error, or the cause when the record lists none.
export function firstError(entry) {
  const first = (entry.errors || [])[0];
  return first ? `${first.pointer}: ${first.message}` : entry.cause;
}

// Why a read that needs a valid model (code links, drift, observations) came back empty: the
// server's `gui.unavailable` (INVALID_MODEL while a record is broken), or a stand-in when `key`
// of the result is null without one. null when the result is there.
export function unavailable(payload, key) {
  const gui = (payload && payload.gui) || {};
  if (gui.unavailable) return gui.unavailable;
  const result = (payload && payload.result) || {};
  return result[key] == null ? { code: 'INVALID_MODEL', message: '' } : null;
}

// One record's repair in the overview table, from gui.repair.byPath: {name, command} (name `repair`
// restores the journal, `rewrite` drafts a Proposal, `discard` removes a duplicate-id copy; a restore that drops outside edits adds
// `rewrite` and `droppedEdits`), {reason} when no route repairs it, or null
// when the server sent no repair report for that file.
export function repairFor(repair, path) {
  return (repair && repair.byPath && repair.byPath[path]) || null;
}

// [name, command] lines under the broken-record table: the one command that repairs every broken
// record in one ChangeSet when the server found one, then `inspan repair --check`. Empty for a valid model.
export function repairCommands(repair) {
  if (!repair) return [];
  return [repair.all ? ['all', repair.all] : null, ['check', repair.check]].filter(Boolean);
}

// How many other broken records one record must be repaired with (every broken record goes in one
// ChangeSet), from a detail's gui.repair.targets; 0 when it is the only one or the count is unknown.
export function othersToRepair(repair) {
  const n = repair && repair.targets;
  return n && n > 1 ? n - 1 : 0;
}
