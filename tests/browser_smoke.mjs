// Uses installed Chrome and Node's built-in CDP WebSocket; no npm packages.
import { spawn } from "node:child_process";
import { readFile, mkdir, writeFile, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import assert from "node:assert/strict";

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const chromePath = process.env.CHROME_PATH || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const root = resolve(import.meta.dirname, "..");
const errors = [];
let chrome, socket, fixture, fixturePort;
let nextId = 0;
const pending = new Map();
function call(method, params = {}) {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 12000);
    pending.set(id, { resolve, reject, timeout }); socket.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const result = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}
async function waitFor(expression, timeout = 10000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await evaluate(expression)) return; await delay(80); }
  throw new Error(`Browser condition timed out: ${expression}\n${await evaluate("document.body.innerText")}`);
}
async function click(selector) {
  await evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
}
async function navigate(path) {
  await evaluate(`import('/static/core.js').then(m=>m.navigate(${JSON.stringify(path)}))`);
}
async function screenshot(name) {
  const result = await call("Page.captureScreenshot", { format: "png" });
  await writeFile(join(root, "build", name), Buffer.from(result.data, "base64"));
}
try {
  fixture = spawn("py", ["-3", "-u", join(root, "tests", "browser_fixture.py")], { cwd: root, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  const port = await new Promise((resolve, reject) => {
    let output = "";
    const timeout = setTimeout(() => reject(new Error("Fixture did not start")), 15000);
    fixture.stdout.on("data", chunk => { output += chunk; const match = output.match(/FIXTURE_PORT=(\d+)/); if (match) { clearTimeout(timeout); resolve(Number(match[1])); } });
    fixture.once("error", reject); fixture.once("exit", code => reject(new Error(`Fixture exited: ${code}`)));
  });
  const profile = await mkdtemp(join(tmpdir(), "otobanana-browser-"));
  fixturePort = port;
  chrome = spawn(chromePath, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--autoplay-policy=no-user-gesture-required", "about:blank"], { windowsHide: true, stdio: "ignore" });
  let debugPort;
  for (let tries = 0; tries < 120; tries++) {
    try { debugPort = Number((await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]); break; } catch { await delay(100); }
  }
  if (!debugPort) throw new Error("Chrome debugging endpoint did not start");
  const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
  socket = new WebSocket(targets.find(target => target.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  socket.addEventListener("message", event => {
    const data = JSON.parse(event.data);
    if (data.id && pending.has(data.id)) {
      const promise = pending.get(data.id); pending.delete(data.id); clearTimeout(promise.timeout);
      if (data.error) promise.reject(new Error(data.error.message)); else promise.resolve(data.result);
    }
    if (data.method === "Runtime.exceptionThrown") errors.push(data.params.exceptionDetails.exception?.description || data.params.exceptionDetails.text);
  });
  await call("Page.enable"); await call("Runtime.enable");
  await call("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await call("Page.addScriptToEvaluateOnNewDocument", { source: "window.__audioInstances=[]; const NativeAudio=window.Audio; window.Audio=function(...args){const audio=new NativeAudio(...args); window.__audioInstances.push(audio); return audio;};" });
  await call("Page.navigate", { url: `http://127.0.0.1:${port}/discover` });
  await waitFor("document.querySelectorAll('.card').length === 18");
  await screenshot("frontend-desktop.png");
  await click(".btn-play");
  await waitFor("window.__audioInstances[0] && window.__audioInstances[0].currentTime > 0.1");
  await evaluate("window.__firstAudio=window.__audioInstances[0]; window.__before=window.__firstAudio.currentTime; window.scrollTo(0,600)");
  await click(".btn-dl");
  await waitFor("document.querySelector('.btn-dl').dataset.taskId");
  await navigate("/downloads");
  await waitFor("document.querySelector('#taskList .panel')");
  assert(await evaluate("window.__firstAudio === window.__audioInstances[0] && !window.__firstAudio.paused"), "Playback was interrupted by navigation");
  await waitFor("document.querySelector('#taskList').innerText.includes('新下载 1')");
  assert(await evaluate("window.__firstAudio.currentTime > window.__before"));
  await evaluate("history.back()");
  await waitFor("location.pathname === '/discover' && document.querySelectorAll('.card').length === 18");
  await waitFor("scrollY >= 500");
  await navigate("/timeline");
  await waitFor("document.querySelector('#pageRoot a[href^=\"/settings?return=\"]')");
  await click('#pageRoot a[href^="/settings?return="]');
  await waitFor("document.querySelector('#loginToken')");
  await evaluate("document.querySelector('#loginToken').value='offline-fixture-credential'");
  await click("#loginSubmit");
  await waitFor("location.pathname === '/timeline' && document.querySelectorAll('.card').length === 18");
  assert(await evaluate("!window.__firstAudio.paused"));
  await navigate("/following");
  await waitFor("document.querySelector('.author-card')");
  await evaluate("document.querySelector('#authorSearch').value='fixture'; document.querySelector('#authorSearch').dispatchEvent(new Event('input'))");
  assert.equal(await evaluate("document.querySelectorAll('.author-card').length"), 1);
  await click(".author-card a");
  await waitFor("document.querySelectorAll('#authorGrid .card').length === 3");
  await click("#selectAll");
  assert.equal(await evaluate("document.querySelectorAll('.card-check:checked').length"), 3);
  await click("#downloadSelected");
  await navigate("/downloads");
  await waitFor("document.querySelector('#taskList')?.innerText.includes('选中作品下载')");
  await waitFor("document.querySelector('#taskList')?.innerText.includes('已存在跳过 1')");
  await navigate("/likes");
  await waitFor("document.querySelectorAll('.card').length === 18");
  await navigate("/discover?tab=new");
  await delay(40); await navigate("/settings");
  await waitFor("document.querySelector('#loginToken')");
  await delay(500);
  assert(await evaluate("!!document.querySelector('#loginToken') && !document.querySelector('#grid')"), "Stale response replaced the settings page");
  await call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await waitFor("getComputedStyle(document.querySelector('#menuToggle')).display !== 'none'");
  await click("#menuToggle");
  assert(await evaluate("document.querySelector('#appNav').classList.contains('open')"));
  await click('.app-nav a[href="/downloads"]');
  await waitFor("document.querySelector('#taskList') && !document.querySelector('#appNav').classList.contains('open')");
  assert(await evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile layout overflowed");
  await screenshot("frontend-mobile.png");
  for (const path of ["/authors/" + "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "/downloads", "/settings"]) {
    await call("Page.navigate", { url: `http://127.0.0.1:${port}${path}` });
    const selector = path.startsWith("/authors/") ? "#authorGrid .card" : path === "/downloads" ? "#taskList" : "#loginToken";
    await waitFor(`location.pathname === ${JSON.stringify(path)} && !!document.querySelector(${JSON.stringify(selector)})`);
  }
  // Author-group paging, buffers, isolated failures and filter races.
  await fetch(`http://127.0.0.1:${port}/__fixture_following`, { method: "POST" });
  await navigate("/following");
  await waitFor("document.querySelector('#refreshFollowing')");
  await waitFor("document.querySelectorAll('.author-group').length === 3");
  const firstGroup = '.author-group[data-user-id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"]';
  const firstCards = `${firstGroup} .group-casts .card`;
  const moreFirst = `${firstGroup} .group-more`;
  await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === 3`);
  const statsNow = () => fetch(`http://127.0.0.1:${port}/__fixture_stats`).then(response => response.json());
  const beforeBuffer = await statsNow();
  const callKey = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee:true:-";
  assert.equal(beforeBuffer.calls[callKey], 1);
  const rowSelector = firstGroup + " .group-casts";
  const initialHeight = await evaluate(`document.querySelector(${JSON.stringify(rowSelector)}).getBoundingClientRect().height`);
  await click(moreFirst);
  await waitFor(`document.querySelector(${JSON.stringify(rowSelector)}).scrollLeft > 100`);
  assert.equal(await evaluate(`document.querySelectorAll(${JSON.stringify(firstCards)}).length`), 3, "Right arrow must browse existing cards before loading");
  async function loadToCount(count) {
    await evaluate(`document.querySelector(${JSON.stringify(rowSelector)}).scrollTo({left:100000, behavior:'instant'})`);
    await waitFor(`(()=>{const row=document.querySelector(${JSON.stringify(rowSelector)}); return row.scrollWidth-row.clientWidth-row.scrollLeft < 4;})()`);
    await click(moreFirst);
    await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === ${count}`);
  }
  await loadToCount(6);
  assert.equal((await statsNow()).calls[callKey], 1, "Buffered items should not cause another request");
  await loadToCount(9);
  await loadToCount(10);
  await waitFor(`document.querySelector(${JSON.stringify(moreFirst)}).disabled`);
  assert(Math.abs(await evaluate(`document.querySelector(${JSON.stringify(rowSelector)}).getBoundingClientRect().height`) - initialHeight) < 5, "Loaded cards must stay in one horizontal row");
  const previousLeft = await evaluate(`document.querySelector(${JSON.stringify(rowSelector)}).scrollLeft`);
  await click(firstGroup + " .group-prev");
  await waitFor(`document.querySelector(${JSON.stringify(rowSelector)}).scrollLeft < ${previousLeft - 100}`);
  assert.equal(await evaluate(`new Set([...document.querySelectorAll(${JSON.stringify(firstCards)})].map(card=>JSON.parse(card.dataset.cast).post_ptr_id)).size`), 10);
  assert.equal(await evaluate(`JSON.parse(document.querySelector(${JSON.stringify(firstCards)}).dataset.cast).post.user.name`), "测试作者 ✨");
  assert(await evaluate(`document.querySelector(${JSON.stringify(firstGroup + ' .thumb img')}).getBoundingClientRect().width > 200`), "Cover inherited avatar sizing");
  await evaluate("document.querySelector('.author-group[data-user-id=\"retry-author\"]').scrollIntoView()");
  await waitFor("document.querySelector('.author-group[data-user-id=\"retry-author\"] .group-more').textContent === '重试加载'");
  await click('.author-group[data-user-id="retry-author"] .group-more');
  await waitFor("document.querySelectorAll('.author-group[data-user-id=\"retry-author\"] .card').length === 3");
  assert.equal(await evaluate(`document.querySelectorAll(${JSON.stringify(firstCards)}).length`), 10);
  await evaluate("document.querySelector('.author-group[data-user-id=\"empty-author\"]').scrollIntoView()");
  await waitFor("document.querySelector('.author-group[data-user-id=\"empty-author\"] .group-message').textContent === '暂无作品'");
  assert((await statsNow()).maximum <= 2, "Author requests exceeded concurrency limit");
  await call("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await waitFor("document.querySelectorAll('.directory-author').length === 3 && getComputedStyle(document.querySelector('#authorDirectory')).display === 'flex'");
  await click('.directory-author[data-author-target="retry-author"]');
  await waitFor("document.querySelector('.author-group[data-user-id=\"retry-author\"]').getBoundingClientRect().top >= 70 && document.querySelector('.author-group[data-user-id=\"retry-author\"]').getBoundingClientRect().top <= 100");
  await waitFor("document.querySelector('.directory-author[data-author-target=\"retry-author\"]').getAttribute('aria-current') === 'location'");
  await screenshot("following-sidebar-desktop.png");
  await click("#authorDirectoryToggle");
  assert(await evaluate("getComputedStyle(document.querySelector('#authorDirectory')).display === 'none'"));
  await click("#authorDirectoryToggle");
  await call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await waitFor("document.querySelector('#authorDirectoryToggle').getAttribute('aria-expanded') === 'false'");
  await click("#authorDirectoryToggle");
  await waitFor("getComputedStyle(document.querySelector('#authorDirectory')).display === 'flex'");
  await evaluate("document.querySelector('#authorSearch').value='重试'; document.querySelector('#authorSearch').dispatchEvent(new Event('input'))");
  assert.equal(await evaluate("document.querySelectorAll('.directory-author').length"), 1);
  await screenshot("following-sidebar-mobile.png");
  await click('.directory-author[data-author-target="retry-author"]');
  assert(await evaluate("getComputedStyle(document.querySelector('#authorDirectory')).display === 'none'"));
  await evaluate("document.querySelector('#authorSearch').value='fixture'; document.querySelector('#authorSearch').dispatchEvent(new Event('input'))");
  assert.equal(await evaluate("document.querySelectorAll('.author-group:not([hidden])').length"), 1);
  await evaluate(`document.querySelector(${JSON.stringify(firstGroup)}).scrollIntoView()`);
  await click(firstGroup + " .btn-play");
  await waitFor("window.__audioInstances.some(audio=>!audio.paused)");
  await navigate("/downloads"); await waitFor("document.querySelector('#taskList')");
  assert(await evaluate("window.__audioInstances.some(audio=>!audio.paused)"));
  await navigate("/following");
  await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === 10`);
  await evaluate("document.querySelector('#adult').checked=false; document.querySelector('#adult').dispatchEvent(new Event('change'))");
  await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === 3 && document.querySelector(${JSON.stringify(firstCards + ' .title')}).textContent.includes('普通')`);
  await evaluate("document.querySelector('#adult').checked=true; document.querySelector('#adult').dispatchEvent(new Event('change'))");
  await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === 10`);
  await click("#refreshFollowing");
  await waitFor(`document.querySelector(${JSON.stringify(moreFirst)})?.disabled && document.querySelectorAll(${JSON.stringify(firstCards)}).length === 0`);
  await evaluate("document.querySelector('#adult').checked=false; document.querySelector('#adult').dispatchEvent(new Event('change'))");
  await waitFor(`document.querySelectorAll(${JSON.stringify(firstCards)}).length === 3`);
  await delay(350);
  assert(await evaluate(`document.querySelector(${JSON.stringify(firstCards + ' .title')}).textContent.includes('普通')`), "Stale adult response replaced filtered items");
  assert(await evaluate("document.documentElement.scrollWidth <= innerWidth"), "Author groups overflowed on mobile");
  await screenshot("following-mobile.png");
  // Global tag search: form, links, case, pagination/retry and auth return.
  await navigate("/discover");
  await waitFor("document.querySelector('#discoverTagInput') && document.querySelector('.card-tags a')");
  await evaluate("document.querySelector('#discoverTagInput').value=' ＃ASMR '; document.querySelector('#discoverSearchForm').requestSubmit()");
  await waitFor("location.pathname === '/search' && document.querySelectorAll('#searchGrid .card').length === 2");
  assert.equal(await evaluate("new URL(location.href).searchParams.get('tag')"), "ASMR");
  await click("#moreSearch");
  await waitFor("document.querySelectorAll('#searchGrid .card').length === 3 && document.querySelector('#moreSearch').hidden");
  await click('#searchGrid .card-tags a[href*="tag=asmr"]');
  await waitFor("new URL(location.href).searchParams.get('tag') === 'asmr' && document.querySelectorAll('#searchGrid .card').length === 2");
  await evaluate("history.back()");
  await waitFor("new URL(location.href).searchParams.get('tag') === 'ASMR' && document.querySelectorAll('#searchGrid .card').length === 3");
  await click("#tagAdult");
  await waitFor("new URL(location.href).searchParams.get('adult') === 'true' && document.querySelector('#searchGrid .title')?.textContent.includes('成人')");
  await evaluate("document.querySelector('#tagSearchInput').value='＃耳かき'; document.querySelector('#tagSearchForm').requestSubmit()");
  await waitFor("new URL(location.href).searchParams.get('tag') === '耳かき' && document.querySelectorAll('#searchGrid .card').length === 2");
  await click("#searchGrid .btn-play");
  await waitFor("window.__audioInstances.some(audio=>!audio.paused)");
  await click("#searchGrid .btn-dl");
  await waitFor("document.querySelector('#searchGrid .btn-dl').dataset.taskId");
  await navigate("/search?tag=RETRY&adult=true");
  await waitFor("document.querySelectorAll('#searchGrid .card').length === 2");
  await click("#moreSearch");
  await waitFor("document.querySelector('#moreSearch').textContent === '重试加载' && !document.querySelector('#moreSearch').disabled");
  assert.equal(await evaluate("document.querySelectorAll('#searchGrid .card').length"), 2);
  await click("#moreSearch");
  await waitFor("document.querySelectorAll('#searchGrid .card').length === 3");
  assert(await evaluate("window.__audioInstances.some(audio=>!audio.paused)"), "Tag search interrupted audio");
  await navigate("/search?tag=missing&adult=true");
  await waitFor("document.querySelector('#searchMessage')?.textContent.includes('找不到该标签')");
  assert.equal(await evaluate("document.querySelectorAll('#searchGrid .card').length"), 0);
  await navigate("/search?tag=empty&adult=true");
  await waitFor("document.querySelector('#searchMessage')?.textContent.includes('暂无可见音频作品')");
  await navigate("/search?tag=slow&adult=true");
  await delay(40); await navigate("/search?tag=asmr&adult=true");
  await waitFor("document.querySelectorAll('#searchGrid .card').length === 2");
  await delay(400);
  assert(await evaluate("document.querySelector('#searchTagTitle').textContent === '#asmr' && !document.querySelector('#searchGrid').innerText.includes('slow')"));
  assert(await evaluate("document.documentElement.scrollWidth <= innerWidth"), "Tag search overflowed on mobile");
  await screenshot("tag-search-mobile.png");
  await call("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await screenshot("tag-search-desktop.png");
  await fetch(`http://127.0.0.1:${port}/api/logout`, { method: "POST" });
  await navigate("/search?tag=LOGIN&adult=true");
  await waitFor("document.querySelector('#searchLogin') && !document.querySelector('#searchLogin').hidden");
  await click("#searchLogin");
  await waitFor("document.querySelector('#loginToken')");
  await evaluate("document.querySelector('#loginToken').value='offline-fixture-credential'");
  await click("#loginSubmit");
  await waitFor("location.pathname === '/search' && new URL(location.href).searchParams.get('tag') === 'LOGIN' && document.querySelectorAll('#searchGrid .card').length === 2");
  await call("Page.navigate", { url: `http://127.0.0.1:${port}/search?tag=ASMR&adult=true` });
  await waitFor("document.querySelectorAll('#searchGrid .card').length === 2");
  assert.deepEqual(errors, [], "Uncaught browser errors");
  console.log("Browser smoke passed: routes, continuous playback, tasks, author directory/paging, tag search, case sensitivity, retry, login return, filter races and mobile layout.");
} finally {
  for (const promise of pending.values()) clearTimeout(promise.timeout);
  if (socket?.readyState === WebSocket.OPEN) { try { await call("Browser.close"); } catch {} }
  socket?.close();
  if (fixturePort) {
    try { await fetch(`http://127.0.0.1:${fixturePort}/__fixture_shutdown`, { method: "POST" }); await delay(700); } catch {}
  }
  if (fixture?.exitCode === null) fixture.kill();
  chrome?.kill();
}
