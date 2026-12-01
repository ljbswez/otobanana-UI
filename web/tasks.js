import { $, api, post, store, events, showToast } from "./core.js";
let timer, fetching = false;
const watched = new Set();
export function watchTask(id) { watched.add(id); wakeTasks(); }
export async function submitDownload(cast, button) {
  if (button.disabled) return;
  button.disabled = true; button.textContent = "加入中…";
  try {
    const data = await post("/api/download", { cast });
    button.dataset.taskId = data.task_id;
    button.textContent = "排队中";
    watchTask(data.task_id);
    showToast("已加入队列，可在下载管理查看进度");
  } catch (error) {
    button.disabled = false; button.textContent = "重试下载";
    showToast(error.message, "bad");
  }
}
export function paintTaskButtons() {
  document.querySelectorAll("[data-task-id]").forEach(button => {
    const task = store.tasks[button.dataset.taskId];
    if (!task) return;
    button.disabled = task.status === "running";
    button.textContent = task.status === "running" ? "处理中" : task.status === "failed" ? "下载失败" : task.skipped ? "已存在" : "已保存";
    button.title = task.msg || task.current || "";
  });
}
export function wakeTasks() { clearTimeout(timer); void pollTasks(); }
async function pollTasks() {
  if (fetching) return;
  const active = Object.values(store.tasks).some(task => task.status === "running");
  if (!active && document.hidden) { timer = setTimeout(pollTasks, 5000); return; }
  fetching = true;
  try {
    store.tasks = await api("/api/tasks");
    let count = 0;
    for (const [id, task] of Object.entries(store.tasks)) {
      if (task.status === "running") count++;
      else if (watched.delete(id)) showToast(task.msg || "任务已完成", task.status === "failed" || task.failed ? "bad" : "ok");
    }
    $("downloadBadge").textContent = count ? String(count) : "";
    paintTaskButtons();
    events.dispatchEvent(new Event("tasks"));
  } catch (error) {
    events.dispatchEvent(new CustomEvent("tasks-error", { detail: error.message }));
  } finally {
    fetching = false;
    const running = Object.values(store.tasks).some(task => task.status === "running") || watched.size;
    const onDownloads = location.pathname === "/downloads";
    if (running || onDownloads) timer = setTimeout(pollTasks, running ? 1000 : 5000);
  }
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) wakeTasks(); });
