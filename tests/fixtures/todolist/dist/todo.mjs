// This module has no DOM dependency. Storage is injected at the application edge.
export const STATUSES = Object.freeze(["todo", "in_progress", "on_hold", "done"]);
export const STATUS_LABELS = Object.freeze({ todo: "대기", in_progress: "진행", on_hold: "보류", done: "완료" });
export const DEFAULT_STATUS = "todo";
export const TITLE_MAX_LENGTH = 120;
export const STORAGE_KEY = "todolist.inspan.v1";
export const SCHEMA_VERSION = 1;
export const CHECKBOX_STATUS = Object.freeze({ checked: "done", unchecked: "todo" });
export const ALLOWED_TRANSITIONS = Object.freeze(
  STATUSES.flatMap(from => STATUSES.filter(to => to !== from).map(to => Object.freeze({ from, to }))),
);

export class TodoError extends Error {
  constructor(code, message, cause) {
    super(message, { cause });
    this.name = "TodoError";
    this.code = code;
  }
}

function normalizedTitle(value) {
  if (typeof value !== "string" || !value.trim()) {
    throw new TodoError("INVALID_TITLE", "할 일을 입력해 주세요.");
  }
  const title = value.trim();
  if (title.length > TITLE_MAX_LENGTH) {
    throw new TodoError("INVALID_TITLE", `할 일은 ${TITLE_MAX_LENGTH}자 이내로 입력해 주세요.`);
  }
  return title;
}

function exactKeys(value, keys) {
  return value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === keys.length
    && keys.every(key => Object.hasOwn(value, key));
}

function isTimestamp(value) {
  if (typeof value !== "string") return false;
  const date = new Date(value);
  return !Number.isNaN(date.valueOf()) && date.toISOString() === value;
}

export function validateState(state) {
  const badData = () => new TodoError(
    "INVALID_DATA",
    "저장된 데이터 형식을 읽을 수 없습니다. 기존 데이터를 보호하기 위해 변경을 멈췄습니다.",
  );
  if (!exactKeys(state, ["schemaVersion", "tasks"])
    || state.schemaVersion !== SCHEMA_VERSION || !Array.isArray(state.tasks)) throw badData();
  const ids = new Set();
  for (const task of state.tasks) {
    if (!exactKeys(task, ["id", "title", "status", "createdAt", "updatedAt"])
      || typeof task.id !== "string" || !/^task_[a-zA-Z0-9_-]{1,128}$/.test(task.id)
      || ids.has(task.id) || !STATUSES.includes(task.status)
      || typeof task.title !== "string" || !task.title.trim()
      || task.title !== task.title.trim() || task.title.length > TITLE_MAX_LENGTH
      || !isTimestamp(task.createdAt) || !isTimestamp(task.updatedAt)) throw badData();
    ids.add(task.id);
  }
  return state;
}

export function decodeState(raw) {
  if (raw === null) return { schemaVersion: SCHEMA_VERSION, tasks: [] };
  let state;
  try {
    state = JSON.parse(raw);
  } catch (cause) {
    throw new TodoError("INVALID_DATA",
      "저장된 데이터를 읽을 수 없습니다. 기존 데이터는 그대로 보존했습니다.", cause);
  }
  return validateState(state);
}

export function addTask(state, title, {
  now = () => new Date().toISOString(),
  newId = () => `task_${globalThis.crypto.randomUUID()}`,
} = {}) {
  validateState(state);
  const cleanTitle = normalizedTitle(title);
  const timestamp = now();
  const task = {
    id: newId(), title: cleanTitle, status: DEFAULT_STATUS,
    createdAt: timestamp, updatedAt: timestamp,
  };
  return validateState({ ...state, tasks: [...state.tasks, task] });
}

export function changeStatus(state, id, status, { now = () => new Date().toISOString() } = {}) {
  validateState(state);
  if (!STATUSES.includes(status)) throw new TodoError("INVALID_STATUS", "사용할 수 없는 상태입니다.");
  const task = state.tasks.find(item => item.id === id);
  if (!task) throw new TodoError("NOT_FOUND", "이 할 일을 찾을 수 없습니다. 목록을 다시 읽어 주세요.");
  if (task.status === status) return state;
  if (!ALLOWED_TRANSITIONS.some(item => item.from === task.status && item.to === status)) {
    throw new TodoError("INVALID_TRANSITION", "이 상태로 변경할 수 없습니다.");
  }
  const updated = { ...task, status, updatedAt: now() };
  return validateState({
    ...state, tasks: state.tasks.map(item => item.id === id ? updated : item),
  });
}

export function summarize(tasks) {
  const counts = { all: tasks.length, todo: 0, in_progress: 0, on_hold: 0, done: 0 };
  for (const task of tasks) counts[task.status] += 1;
  return { ...counts, percent: counts.all ? Math.round(counts.done / counts.all * 100) : 0 };
}

export function createRepository(storage, options = {}) {
  function read() {
    let raw;
    try {
      raw = storage.getItem(STORAGE_KEY);
    } catch (cause) {
      throw new TodoError("READ_FAILED", "브라우저 저장소에 접근할 수 없습니다. 저장 권한을 확인해 주세요.", cause);
    }
    return decodeState(raw);
  }
  function commit(transform) {
    // Reload before each edit so sequential edits from other tabs are preserved.
    // localStorage does not provide a transaction across simultaneous tab writes.
    const current = read();
    const next = transform(current);
    if (next === current) return current;
    try {
      storage.setItem(STORAGE_KEY, JSON.stringify(validateState(next)));
    } catch (cause) {
      if (cause instanceof TodoError) throw cause;
      throw new TodoError("WRITE_FAILED",
        "저장하지 못했습니다. 입력과 기존 목록은 유지됩니다. 브라우저 저장 공간과 권한을 확인해 주세요.", cause);
    }
    return next;
  }
  return Object.freeze({
    read,
    add: title => commit(state => addTask(state, title, options)),
    setStatus: (id, status) => commit(state => changeStatus(state, id, status, options)),
  });
}
