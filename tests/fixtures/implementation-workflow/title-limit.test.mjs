// Copied into a fresh TodoList fixture. Values come from the fictional request,
// independently of the implementation's exported constant.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { addTask, changeStatus, decodeState, createRepository, TITLE_MAX_LENGTH,
  STORAGE_KEY, SCHEMA_VERSION } from "../dist/todo.mjs";

const now = "2026-10-22T00:00:00.000Z";
const options = { now: () => now, newId: () => "task_limit" };
const empty = () => decodeState(null);

test("accepted requirement is 160 UTF-16 units after trimming", t => {
  t.diagnostic(`Runtime: Node ${process.version}`);
  assert.equal(TITLE_MAX_LENGTH, 160);
  const result = addTask(empty(), `  ${"가".repeat(160)}  `, options);
  assert.equal(result.tasks[0].title, "가".repeat(160));
  assert.throws(() => addTask(empty(), "가".repeat(161), options), { code: "INVALID_TITLE" });
  assert.throws(() => addTask(empty(), " \t ", options), { code: "INVALID_TITLE" });
});

test("the existing JS string-length convention is preserved", () => {
  assert.equal(addTask(empty(), "🙂".repeat(80), options).tasks[0].title.length, 160);
  assert.throws(() => addTask(empty(), "🙂".repeat(81), options), { code: "INVALID_TITLE" });
});

test("old v1 data remains readable and status changes preserve identity/title", () => {
  const legacy = { schemaVersion: 1, tasks: [{ id: "task_old", title: "가".repeat(120),
    status: "on_hold", createdAt: now, updatedAt: now }] };
  const loaded = decodeState(JSON.stringify(legacy));
  assert.deepEqual(loaded, legacy);
  assert.deepEqual(changeStatus(loaded, "task_old", "done", options).tasks[0],
    { ...legacy.tasks[0], status: "done", updatedAt: now });
  assert.deepEqual(loaded, legacy);
});

test("160-unit titles persist with the same key/version and reject invalid stored data", () => {
  assert.equal(STORAGE_KEY, "todolist.inspan.v1");
  assert.equal(SCHEMA_VERSION, 1);
  let raw = null;
  const store = { getItem(key) { assert.equal(key, "todolist.inspan.v1"); return raw; },
    setItem(key, value) { assert.equal(key, "todolist.inspan.v1"); raw = value; } };
  const created = createRepository(store, options).add("가".repeat(160));
  assert.deepEqual(createRepository(store).read(), created);
  assert.equal(changeStatus(created, "task_limit", "on_hold", options).tasks[0].title.length, 160);
  const invalid = structuredClone(created);
  invalid.tasks[0].title += "가";
  assert.throws(() => decodeState(JSON.stringify(invalid)), { code: "INVALID_DATA" });
});

test("the real input hint advertises the accepted boundary", () => {
  const html = readFileSync(new URL("../dist/index.html", import.meta.url), "utf8");
  assert.match(html, /id="input-hint">160자 이내 · Enter로 추가</);
  assert.doesNotMatch(html, /120자 이내/);
});
