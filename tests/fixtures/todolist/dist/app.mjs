import {
  createRepository, STATUS_LABELS, STATUSES, CHECKBOX_STATUS, STORAGE_KEY, summarize,
} from "./todo.mjs";

const $ = selector => document.querySelector(selector);
const input = $("#new-task");
const list = $("#task-list");
const filterButtons = [...document.querySelectorAll("[data-filter]")];
let state = { schemaVersion: 1, tasks: [] };
let filter = "all";
let blocked = true;
let repository;

$("#today").textContent = new Intl.DateTimeFormat("ko-KR", {
  year: "numeric", month: "long", day: "numeric", weekday: "long",
}).format(new Date());

function announce(message) {
  $("#announcement").textContent = message;
}

function clearErrors() {
  $("#storage-error").hidden = true;
  $("#input-error").hidden = true;
  input.removeAttribute("aria-invalid");
}

function setStorageLabel(message, failed = false) {
  $("#storage-label").textContent = message;
  $("#storage-status").classList.toggle("failed", failed);
}

function showError(error) {
  const message = error.message || "목록을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.";
  if (error.code === "INVALID_TITLE") {
    $("#input-error").textContent = message;
    $("#input-error").hidden = false;
    input.setAttribute("aria-invalid", "true");
    input.focus();
    return;
  }
  if (["INVALID_DATA", "READ_FAILED"].includes(error.code) || !repository) blocked = true;
  $("#storage-error-text").textContent = message;
  $("#storage-error").hidden = false;
  setStorageLabel("저장 상태 확인 필요", true);
  render();
}

function render({ focusId, control } = {}) {
  const counts = summarize(state.tasks);
  for (const button of filterButtons) {
    const active = button.dataset.filter === filter;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
    button.querySelector("[data-count]").textContent = counts[button.dataset.filter];
  }
  $("#progress").value = counts.percent;
  $("#progress").textContent = `${counts.percent}%`;
  $("#progress-percent").textContent = `${counts.percent}%`;
  $("#progress-fraction").textContent = `${counts.done} / ${counts.all} 완료`;
  $("#progress-copy").textContent = counts.all === 0
    ? "첫 번째 할 일을 기록해 보세요."
    : counts.done === counts.all ? "모두 끝냈어요. 잘 마무리한 하루를 즐기세요."
      : `앞으로 ${counts.all - counts.done}개, 나만의 속도로 해봐요.`;
  const visible = state.tasks.filter(task => filter === "all" || task.status === filter);
  $("#list-heading").firstChild.textContent = filter === "all" ? "전체 할 일 " : `${STATUS_LABELS[filter]} 중인 할 일 `;
  if (filter === "done") $("#list-heading").firstChild.textContent = "완료한 할 일 ";
  $("#visible-count").textContent = visible.length;
  input.disabled = blocked;
  $("#add-button").disabled = blocked;
  list.replaceChildren();
  let focusTarget;
  for (const task of visible) {
    const row = $("#task-template").content.firstElementChild.cloneNode(true);
    row.dataset.id = task.id;
    row.dataset.status = task.status;
    row.querySelector(".task-title").textContent = task.title;
    row.querySelector(".task-meta").textContent = task.status === "done"
      ? "완료했어요 · 언제든 다시 시작할 수 있어요"
      : task.status === "in_progress" ? "지금 하고 있는 일"
        : task.status === "on_hold" ? "잠시 멈춘 일 · 준비되면 다시 시작해요" : "시작을 기다리는 일";
    const checkbox = row.querySelector(".task-checkbox");
    checkbox.checked = task.status === "done";
    checkbox.disabled = blocked;
    checkbox.setAttribute("aria-label", `${task.title} 완료`);
    const select = row.querySelector(".task-status");
    for (const status of STATUSES) {
      const option = document.createElement("option");
      option.value = status;
      option.textContent = STATUS_LABELS[status];
      select.append(option);
    }
    select.value = task.status;
    select.disabled = blocked;
    row.querySelector(".status-control > span").textContent = `${task.title} 상태`;
    if (task.id === focusId) focusTarget = control === "checkbox" ? checkbox : select;
    list.append(row);
  }
  $("#empty-state").hidden = visible.length !== 0;
  $("#empty-heading").textContent = blocked ? "저장된 목록을 확인해 주세요."
    : counts.all === 0 ? "가벼운 시작, 첫 번째 할 일" : `${STATUS_LABELS[filter]} 상태의 할 일이 없어요.`;
  $("#empty-copy").textContent = blocked ? "데이터를 보호하기 위해 변경을 잠시 멈췄어요.\n위 안내를 확인한 뒤 목록을 다시 읽어 주세요."
    : counts.all === 0 ? "작은 일 하나도 좋아요.\n위에 적고 나만의 목록을 시작해 보세요."
      : "다른 목록에서 할 일을 확인하거나\n새로운 할 일을 기록해 보세요.";
  $("#empty-action").hidden = blocked;
  $("#empty-action").textContent = counts.all === 0 ? "첫 할 일 적기 ↗" : "전체 할 일 보기 ↗";
  if (focusId) (focusTarget ?? filterButtons.find(button => button.dataset.filter === filter)).focus();
}

function refresh(isExternal = false) {
  try {
    // Access to localStorage itself may throw in restricted browser contexts.
    repository ??= createRepository(window.localStorage);
    state = repository.read();
    blocked = false;
    clearErrors();
    render();
    setStorageLabel(state.tasks.length ? "이 브라우저에 저장됨" : "이 브라우저에 저장");
    if (isExternal) announce("다른 탭의 변경을 반영했습니다.");
  } catch (error) {
    showError(error);
  }
}

$("#add-form").addEventListener("submit", event => {
  event.preventDefault();
  if (blocked) return;
  clearErrors();
  try {
    state = repository.add(input.value);
    input.value = "";
    filter = "all";
    render();
    input.focus();
    setStorageLabel("이 브라우저에 저장됨");
    announce("새 할 일을 추가했습니다.");
  } catch (error) {
    showError(error);
  }
});
input.addEventListener("input", () => {
  input.removeAttribute("aria-invalid");
  $("#input-error").hidden = true;
});

list.addEventListener("change", event => {
  const row = event.target.closest(".task-row");
  if (!row || blocked) return;
  const checkbox = event.target.matches(".task-checkbox");
  const status = checkbox
    ? CHECKBOX_STATUS[event.target.checked ? "checked" : "unchecked"] : event.target.value;
  const focus = { focusId: row.dataset.id, control: checkbox ? "checkbox" : "select" };
  clearErrors();
  try {
    state = repository.setStatus(row.dataset.id, status);
    render(focus);
    setStorageLabel("이 브라우저에 저장됨");
    announce(`${STATUS_LABELS[status]} 상태로 변경했습니다.`);
  } catch (error) {
    showError(error);
    render(focus); // Restore a checkbox/select that changed before a failed save.
  }
});

for (const button of filterButtons) {
  button.addEventListener("click", () => {
    filter = button.dataset.filter;
    render();
    announce(`${filter === "all" ? "전체" : STATUS_LABELS[filter]} 목록, ${list.children.length}개.`);
  });
}
$("#empty-action").addEventListener("click", () => {
  filter = "all";
  render();
  input.focus();
});
$("#retry").addEventListener("click", () => refresh());
window.addEventListener("storage", event => {
  if (event.key === STORAGE_KEY || event.key === null) refresh(true);
});
document.addEventListener("keydown", event => {
  if (event.key.toLowerCase() !== "n" || event.isComposing || event.ctrlKey || event.metaKey || event.altKey
    || event.target.closest("input, textarea, select, [contenteditable]")) return;
  event.preventDefault();
  if (!blocked) input.focus();
});
refresh();
