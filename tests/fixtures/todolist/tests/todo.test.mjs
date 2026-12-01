import { test } from "node:test";
import assert from "node:assert/strict";
import {
  addTask, changeStatus, createRepository, decodeState, summarize,
  ALLOWED_TRANSITIONS, STATUSES, STORAGE_KEY, TITLE_MAX_LENGTH, CHECKBOX_STATUS,
} from "../dist/todo.mjs";

const time = "2026-10-20T10:00:00.000Z";
const later = "2026-10-20T11:00:00.000Z";
const empty = () => decodeState(null);
const options = { now: () => time, newId: () => "task_test1" };
const one = () => addTask(empty(), "첫 번째 할 일", options);
const code = expected => error => error.code === expected;
function storage(initial = null) {
  let raw = initial;
  return {
    getItem: key => { assert.equal(key, STORAGE_KEY); return raw; },
    setItem: (key, value) => { assert.equal(key, STORAGE_KEY); raw = value; },
    raw: () => raw,
  };
}

test("a task starts in todo, trims the title, and preserves the input state", () => {
  const original = empty();
  const result = addTask(original, "  코어 검증하기  ", options);
  assert.deepEqual(original, empty());
  assert.deepEqual(result.tasks[0], {
    id: "task_test1", title: "코어 검증하기", status: "todo", createdAt: time, updatedAt: time,
  });
});

test("blank and oversized titles fail; the exact limit succeeds", () => {
  for (const title of ["", " \n\t ", "가".repeat(TITLE_MAX_LENGTH + 1)]) {
    assert.throws(() => addTask(empty(), title, options), code("INVALID_TITLE"));
  }
  assert.equal(addTask(empty(), "가".repeat(TITLE_MAX_LENGTH), options).tasks[0].title.length, 120);
});

test("duplicate titles are allowed; duplicate IDs are rejected", () => {
  const first = one();
  const result = addTask(first, first.tasks[0].title, { ...options, newId: () => "task_test2" });
  assert.equal(result.tasks.length, 2);
  assert.throws(() => addTask(first, "다른 제목", options), code("INVALID_DATA"));
});

const expectedStates = ["todo", "in_progress", "on_hold", "done"];
const expectedTransitions = expectedStates.flatMap(from =>
  expectedStates.filter(to => to !== from).map(to => ({ from, to })));

test("the four states support all twelve directed transitions", () => {
  assert.deepEqual(STATUSES, expectedStates);
  assert.deepEqual(ALLOWED_TRANSITIONS, expectedTransitions);
});

for (const { from, to } of expectedTransitions) {
  test(`status ${from} → ${to} preserves identity and title`, () => {
    const initial = changeStatus(one(), "task_test1", from);
    const result = changeStatus(initial, "task_test1", to, { now: () => later });
    assert.equal(initial.tasks[0].status, from);
    assert.deepEqual(result.tasks[0], { ...initial.tasks[0], status: to, updatedAt: later });
  });
}

test("invalid statuses and unknown task IDs fail", () => {
  assert.throws(() => changeStatus(one(), "task_test1", "unknown"), code("INVALID_STATUS"));
  assert.throws(() => changeStatus(one(), "task_missing", "done"), code("NOT_FOUND"));
});

test("a no-op does not change the timestamp or state", () => {
  const initial = one();
  assert.equal(changeStatus(initial, "task_test1", "todo", { now: () => later }), initial);
});

test("summary counts every status and handles an empty list", () => {
  assert.deepEqual(summarize([]), { all: 0, todo: 0, in_progress: 0, on_hold: 0, done: 0, percent: 0 });
  assert.deepEqual(summarize(STATUSES.map(status => ({ status }))),
    { all: 4, todo: 1, in_progress: 1, on_hold: 1, done: 1, percent: 25 });
});

test("saving and reloading preserve data, including HTML as plain text", () => {
  const store = storage();
  const repo = createRepository(store, options);
  const title = '<img src=x onerror="alert(1)">';
  const created = repo.add(title);
  assert.deepEqual(createRepository(store).read(), created);
  assert.equal(created.tasks[0].title, title);
});

test("a write failure leaves stored bytes and caller state unchanged", () => {
  const raw = JSON.stringify(one());
  const store = storage(raw);
  store.setItem = () => { throw new Error("quota"); };
  const repo = createRepository(store, options);
  const before = repo.read();
  assert.throws(() => repo.setStatus("task_test1", "done"), code("WRITE_FAILED"));
  assert.deepEqual(before, one());
  assert.equal(store.raw(), raw);
});

test("failed creation does not create a phantom task", () => {
  const store = storage();
  store.setItem = () => { throw new Error("denied"); };
  assert.throws(() => createRepository(store, options).add("추가 실패"), code("WRITE_FAILED"));
  assert.equal(store.raw(), null);
});

test("storage read failure is reported and never followed by a write", () => {
  const store = { getItem() { throw new Error("denied"); }, setItem() { assert.fail("must not write"); } };
  assert.throws(() => createRepository(store).add("읽기 실패"), code("READ_FAILED"));
});

test("malformed, unknown-version and invalid stored data are preserved without writes", () => {
  const invalid = [
    "", "{", "null", "[]", '{"schemaVersion":2,"tasks":[]}',
    JSON.stringify({ ...one(), extra: true }),
    JSON.stringify({ schemaVersion: 1, tasks: [one().tasks[0], one().tasks[0]] }),
    ...[
      { status: "unknown" }, { title: "" }, { title: " padded " }, { id: "../task" },
      { updatedAt: "not-a-date" }, { extra: true },
    ].map(patch => JSON.stringify({ schemaVersion: 1, tasks: [{ ...one().tasks[0], ...patch }] })),
  ];
  for (const raw of invalid) {
    const store = storage(raw);
    store.setItem = () => assert.fail("corrupt data must not be overwritten");
    const repo = createRepository(store, options);
    assert.throws(() => repo.read(), code("INVALID_DATA"));
    assert.throws(() => repo.add("새 작업"), code("INVALID_DATA"));
    assert.equal(store.raw(), raw);
  }
});

test("sequential changes in two tabs load the latest stored state", () => {
  const store = storage();
  const first = createRepository(store, options);
  const second = createRepository(store, { ...options, newId: () => "task_test2" });
  first.read();
  second.add("다른 탭에서 추가");
  first.add("첫 탭에서 추가");
  assert.equal(first.read().tasks.length, 2);
  assert.equal(second.read().tasks.length, 2);
});

test("no-op status changes do not require a storage write", () => {
  const store = storage(JSON.stringify(one()));
  store.setItem = () => assert.fail("must not write");
  assert.deepEqual(createRepository(store).setStatus("task_test1", "todo"), one());
});

test("legacy v1 data loads unchanged without a migration write", () => {
  const legacy = {
    schemaVersion: 1,
    tasks: ["todo", "in_progress", "done"].map((status, index) => ({
      id: `task_legacy${index}`, title: `기존 항목 ${index}`, status, createdAt: time, updatedAt: time,
    })),
  };
  const raw = JSON.stringify(legacy, null, 2);
  const store = storage(raw);
  store.setItem = () => assert.fail("reading legacy data must not rewrite it");
  assert.deepEqual(createRepository(store).read(), legacy);
  assert.equal(store.raw(), raw);
});

test("holding one legacy task preserves the other tasks and survives reload", () => {
  const legacy = addTask(one(), "그대로 둘 항목", { ...options, newId: () => "task_other" });
  const store = storage(JSON.stringify(legacy));
  const updated = createRepository(store, { now: () => later }).setStatus("task_test1", "on_hold");
  assert.equal(updated.schemaVersion, 1);
  assert.deepEqual(updated.tasks[1], legacy.tasks[1]);
  assert.deepEqual(createRepository(store).read(), updated);
  const resumed = createRepository(store).setStatus("task_test1", "in_progress");
  assert.equal(resumed.tasks[0].status, "in_progress");
  assert.deepEqual(resumed.tasks[1], legacy.tasks[1]);
});

test("a failed hold write preserves the original bytes and state", () => {
  const raw = JSON.stringify(one(), null, 2);
  const store = storage(raw);
  store.setItem = () => { throw new Error("quota"); };
  assert.throws(() => createRepository(store).setStatus("task_test1", "on_hold"), code("WRITE_FAILED"));
  assert.equal(store.raw(), raw);
  assert.equal(createRepository(store).read().tasks[0].status, "todo");
});

test("held tasks remain incomplete and checkbox actions still mean done then todo", () => {
  const held = changeStatus(one(), "task_test1", "on_hold");
  assert.deepEqual(summarize(held.tasks),
    { all: 1, todo: 0, in_progress: 0, on_hold: 1, done: 0, percent: 0 });
  const completed = changeStatus(held, "task_test1", CHECKBOX_STATUS.checked);
  assert.equal(completed.tasks[0].status, "done");
  assert.equal(summarize(completed.tasks).percent, 100);
  const unchecked = changeStatus(completed, "task_test1", CHECKBOX_STATUS.unchecked);
  assert.equal(unchecked.tasks[0].status, "todo");
});
