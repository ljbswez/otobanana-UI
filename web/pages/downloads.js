import { $, esc, store, events } from "../core.js";
import { wakeTasks } from "../tasks.js";
export async function mount(ctx) {
  await ctx.template("downloads"); if (!ctx.active()) return;
  function render() {
    const filter = $("taskFilter").value;
    const tasks = Object.entries(store.tasks).sort((a, b) => Number(b[1].status === "running") - Number(a[1].status === "running") || (b[1].created_at || 0) - (a[1].created_at || 0));
    $("taskCount").textContent = `${tasks.length} 个任务 · ${tasks.filter(([, task]) => task.status === "running").length} 个进行中`;
    const visible = tasks.filter(([, task]) => filter === "all" || (filter === "running" ? task.status === "running" : task.status !== "running"));
    $("taskList").innerHTML = visible.length ? visible.map(([, task]) => {
      const running = task.status === "running", total = task.total || 0, done = task.done || 0;
      const percent = running && task.discovering ? 0 : total ? Math.min(100, done / total * 100) : 0;
      return `<article class="panel"><div class="task-line"><h2>${esc(task.title || (task.kind === "batch" ? "作者批量下载" : "作品下载"))}</h2>
        <span class="task-status ${esc(task.status)}">${running ? "处理中" : task.status === "failed" || task.failed ? "处理结束 · 有失败" : "处理完成"}</span></div>
        <div class="task-line"><span>${task.author ? esc(task.author) : ""}</span><time>${task.created_at ? esc(new Date(task.created_at * 1000).toLocaleString()) : ""}</time></div>
        <div class="task-progress"><span style="width:${percent}%"></span></div>
        <p>${running && task.discovering ? `已处理 ${done} 个，按页读取中` : `已处理 ${done}/${total}`} · 新下载 ${task.success || 0} · 已存在跳过 ${task.skipped || 0} · 失败 ${task.failed || 0}</p>
        <p class="${task.status === "failed" ? "error" : "muted"}">${esc(task.msg || task.current || "等待处理")}</p><p class="muted">保存目录：${esc(task.download_dir || "未提供")}</p></article>`;
    }).join("") : '<div class="panel muted">暂无任务。在作品卡片或作者页发起下载后，可在这里查看进度。</div>';
    $("taskError").textContent = "";
  }
  ctx.listen(events, "tasks", render);
  ctx.listen(events, "tasks-error", event => { $("taskError").textContent = "任务状态获取失败：" + event.detail; });
  ctx.listen($("taskFilter"), "change", render);
  ctx.listen($("refreshTasks"), "click", wakeTasks);
  render(); wakeTasks();
}
