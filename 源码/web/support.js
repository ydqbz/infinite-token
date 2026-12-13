"use strict";

const supportContacts = [
  ["微信", "Mihuamei18", "wechat"],
  ["QQ", "76548998", "qq"],
  ["抖音", "258417639qh", "douyin"]
];
const githubHome = "https://github.com/ydqbz";
const projectHome = githubHome + "/infinite-token";

function feedbackPage() {
  const channels = supportContacts.map(([label, value, platform], i) => `<li>
    <span class="contact-mark contact-${platform}" aria-hidden="true"></span>
    <div><span class="contact-type">${label}</span><code>${value}</code></div>
    <button class="copy-contact" data-copy-contact="${i}" aria-label="复制${label}号">复制</button>
  </li>`).join("");
  return `<div class="feedback-layout">
    <section class="panel author-profile" aria-label="作者信息">
      <div class="author-symbol"><img src="/assets/brand.svg" width="52" height="40" alt=""></div>
      <div><span class="contact-type">项目作者</span><h2>ydqbz</h2></div>
      <a class="support-link" href="${githubHome}" rel="noopener noreferrer" target="_blank">GitHub主页 ↗</a>
    </section>
    <section class="panel feedback-issue">
      <h2>问题与建议</h2>
      <p>遇到用量统计、计价或更新问题？在GitHub提交反馈时，可以附上软件版本和复现步骤。</p>
      <div class="feedback-actions">
        <a class="support-cta" href="${projectHome}/issues/new" rel="noopener noreferrer" target="_blank">提交问题 ↗</a>
        <a class="support-link" href="${projectHome}/issues" rel="noopener noreferrer" target="_blank">查看已有反馈 ↗</a>
      </div>
    </section>
    <section class="panel contact-methods"><h2>联系作者</h2><ul>${channels}</ul></section>
  </div>`;
}

async function copyContact(button) {
  const [label, value] = supportContacts[Number(button.dataset.copyContact)];
  try {
    await navigator.clipboard.writeText(value);
    toast(label + "号已复制");
  } catch {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(button.closest("li").querySelector("code"));
    selection.removeAllRanges();
    selection.addRange(range);
    let copied = false;
    try { copied = document.execCommand("copy"); } catch {}
    toast(copied ? label + "号已复制" : "已选中账号，可手动复制");
  }
}

function releaseText(body) {
  return String(body || "").replace(/\r/g, "").split("\n")
    .map(line => line.trim()).filter(Boolean);
}

function fillReleaseNotes(notes) {
  const items = list(notes);
  const latest = releaseText(items[0]?.body);
  const bullets = latest.filter(line => /^[-*]\s+/.test(line));
  const excerpt = bullets.length ? bullets : latest.filter(line => !/^#{1,6}\s/.test(line));
  const synopsis = $("update-synopsis");
  synopsis.replaceChildren();
  for (const line of excerpt.slice(0, 2)) {
    const p = document.createElement("p");
    p.textContent = line.replace(/^[-*]\s+/, "");
    synopsis.append(p);
  }
  const entries = $("release-entries");
  entries.replaceChildren();
  for (const note of items) {
    const article = document.createElement("article");
    const heading = document.createElement("h3");
    heading.textContent = "v" + note.version;
    article.append(heading);
    for (const line of releaseText(note.body)) {
      const p = document.createElement("p");
      if (/^#{1,6}\s/.test(line)) p.className = "note-section";
      p.textContent = line.replace(/^#{1,6}\s+/, "").replace(/^[-*]\s+/, "• ");
      article.append(p);
    }
    entries.append(article);
  }
}

function initSupport() {
  const dialog = $("update-window");
  const changesDialog = $("whats-new");
  const flowPhases = ["checking", "downloading", "installing"];
  const displayed = new Set();
  let current = {phase: "idle", currentVersion: "", notes: []};
  let lastNotes = "";
  let timer;
  let revision = 0;
  let pending = false;
  let preferencesLoaded = false;
  let changesReady = false;
  let manualFeedback = false;

  document.addEventListener("click", event => {
    const button = event.target.closest("button[data-copy-contact]");
    if (button) copyContact(button);
    if (event.target.closest("[data-show-changes]")) openChanges();
  });

  function openChanges() {
    if (!changesReady || document.querySelector("dialog[open]")) return;
    changesDialog.showModal();
    changesDialog.querySelector(".change-list").scrollTop = 0;
    $("whats-new-title").focus({preventScroll: true});
  }

  function showUnreadChanges() {
    if (state.view === "settings" || InfiniteBoost.active) return;
    if (preferencesLoaded && !document.hidden && prefs.seenChangeBatch !== changesDialog.dataset.batch) openChanges();
  }

  // A manual install has the bundled notes. An in-app upgrade can include several releases.
  async function loadInstalledNotes() {
    const installed = await get("/api/installed-notes");
    // Portable installs and in-app upgrades share one acknowledgement per release.
    changesDialog.dataset.batch = "release-" + installed.version;
    if (!list(installed.notes).length) return;
    const rows = changesDialog.querySelector(".change-list");
    rows.replaceChildren();
    for (const item of installed.notes) {
      const group = document.createElement("div");
      const title = document.createElement("dt");
      title.textContent = "v" + item.version;
      group.append(title);
      for (const line of releaseText(item.body)) {
        const entry = document.createElement("dd");
        entry.textContent = line.replace(/^#{1,6}\s+/, "").replace(/^[-*]\s+/, "• ");
        group.append(entry);
      }
      rows.append(group);
    }
  }

  function acknowledgeChanges() {
    if (prefs.seenChangeBatch !== changesDialog.dataset.batch)
      savePreference({seenChangeBatch: changesDialog.dataset.batch}, {keepalive: true});
  }
  changesDialog.addEventListener("submit", acknowledgeChanges);
  changesDialog.addEventListener("cancel", acknowledgeChanges);
  changesDialog.addEventListener("close", () => draw(current));

  $("release-details").addEventListener("toggle", event => {
    const details = event.currentTarget;
    details.querySelector("summary").textContent = details.open ? "收起更新详情" : "查看更新详情";
    $("update-body").scrollTop = 0;
  });

  function openUpdate() {
    if (!dialog.open) {
      $("release-details").open = false;
      dialog.showModal();
      $("update-body").scrollTop = 0;
      $("update-heading").focus();
    }
  }

  function draw(snapshot) {
    current = snapshot;
    const {phase, currentVersion, latestVersion, canInstall, installResult} = snapshot;
    if (dialog.dataset.phase !== phase) $("update-body").scrollTop = 0;
    dialog.dataset.phase = phase;
    if (manualFeedback && ["current","available","error"].includes(phase)) {
      manualFeedback = false;
      const result = {current:"已是最新版",available:"有新版本",error:"检查失败"}[phase];
      $("update-caption").textContent = result;
      $("check-update").setAttribute("aria-label", result + "，点击再次检查");
      toast(result + (phase === "current" && currentVersion ? " · v" + currentVersion : ""));
    }
    const available = phase === "available";
    const progress = phase === "downloading";
    const failure = installResult?.status === "failed";
    const resultKey = failure ? "failure-" + installResult.time + "-" + installResult.version : "";
    const headings = {idle: "软件更新", checking: "正在检查更新", current: "已是最新版本",
      available: "发现新版本", downloading: "正在下载更新", installing: "正在安装更新", error: "更新未完成"};
    const hasNew = latestVersion && latestVersion !== currentVersion;
    if (currentVersion) {
      const version = $("running-version");
      version.title = "v" + currentVersion;
      version.textContent = version.title.replace(/-preview$/, "预览");
    }
    $("update-heading").textContent = failure && phase === "current" && prefs.lastUpdateFailure !== resultKey
      ? "上次更新未完成" : headings[phase] || "软件更新";
    $("update-versions").textContent = currentVersion ? "当前 v" + currentVersion + (hasNew ? "　→　v" + latestVersion : "") : "";
    const note = phase === "error" ? snapshot.error || "检查或下载失败，请稍后重试。"
      : phase === "installing" ? "应用正在重启，安装结果可在新版的更新窗口查看。"
      : available && !canInstall ? "当前运行方式支持手动下载便携包。" : "";
    $("update-result").textContent = note;
    $("update-result").hidden = !note;
    const notesKey = JSON.stringify(snapshot.notes || []);
    if (lastNotes !== notesKey) {
      lastNotes = notesKey;
      fillReleaseNotes(snapshot.notes);
      $("release-details").open = false;
    }
    const hasNotes = hasNew && list(snapshot.notes).length > 0 && phase !== "checking";
    $("release-details").hidden = !hasNotes;
    $("update-synopsis").hidden = !hasNotes || !available;
    $("update-transfer").hidden = !progress;
    if (progress) {
      const bytes = Math.max(0, Number(snapshot.downloadedBytes) || 0);
      const total = Math.max(0, Number(snapshot.totalBytes) || 0);
      const bar = $("update-progress");
      const size = n => (n / 1048576).toFixed(1) + "MiB";
      if (total) {
        bar.max = total;
        bar.value = Math.min(bytes, total);
      } else {
        bar.removeAttribute("value");
      }
      $("transfer-label").textContent = total ? size(bytes) + " / " + size(total) : "已下载" + size(bytes);
    }
    $("last-install").hidden = !installResult;
    $("last-install").textContent = installResult ? "上次更新 · v" + installResult.version + "　" +
      (installResult.message || (failure ? "安装失败" : "安装成功")) : "";
    $("last-install").classList.toggle("install-warning", failure);
    $("skip-update").hidden = !available;
    $("later-update").hidden = !available;
    $("start-update").hidden = !available || !canInstall;
    $("release-site").hidden = !available || canInstall;
    $("retry-update").hidden = phase !== "error" && phase !== "idle";
    $("done-update").hidden = available;
    if (window.TokenStartup || document.visibilityState !== "visible" || document.querySelector("dialog[open]")) return;
    if (failure && preferencesLoaded && prefs.lastUpdateFailure !== resultKey && !displayed.has(resultKey)) {
      displayed.add(resultKey);
      openUpdate();
      savePreference({lastUpdateFailure: resultKey});
    } else if (available && snapshot.showPrompt && !displayed.has(latestVersion)) {
      displayed.add(latestVersion);
      openUpdate();
    }
  }

  async function send(action) {
    const response = await fetch("/api/update" + (action ? "/" + action : ""), {
      cache: "no-store", method: action ? "POST" : "GET",
      headers: action ? {"X-Infinite-Token": "1"} : {}
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "服务返回" + response.status);
    return data;
  }

  function schedule() {
    clearTimeout(timer);
    const active = flowPhases.includes(current.phase);
    timer = setTimeout(poll, active ? 1000 : current.phase === "idle" ? 7000 : 30000);
  }

  async function poll() {
    if (pending) return;
    const id = ++revision;
    try {
      const snapshot = await send();
      if (id === revision) draw(snapshot);
    } catch (error) {
      if (id === revision && dialog.open && current.phase !== "installing")
        draw({...current, phase: "error", error: "暂时无法连接本地更新服务。"});
    } finally {
      if (id === revision) schedule();
    }
  }

  async function command(action) {
    if (pending) return;
    clearTimeout(timer);
    ++revision;
    pending = true;
    const dismiss = action === "skip" || action === "later";
    if (action === "check") {
      openUpdate();
      draw({...current, phase: "checking"});
    }
    const buttons = dialog.querySelectorAll(".update-actions button");
    buttons.forEach(b => b.disabled = true);
    try {
      const snapshot = await send(action);
      if (dismiss) {
        displayed.add(current.latestVersion);
        dialog.close();
      }
      draw(snapshot);
    } catch (error) {
      draw({...current, phase: "error", error: error.message});
    } finally {
      pending = false;
      buttons.forEach(b => b.disabled = false);
      schedule();
    }
  }

  function dismiss() {
    if (pending) return;
    if (current.phase === "available") command("later");
    else dialog.close();
  }

  $("check-update").addEventListener("click", () => {
    manualFeedback = true;
    openUpdate();
    if (flowPhases.includes(current.phase)) poll();
    else command("check");
  });
  $("close-update").addEventListener("click", dismiss);
  $("done-update").addEventListener("click", dismiss);
  $("skip-update").addEventListener("click", () => command("skip"));
  $("later-update").addEventListener("click", () => command("later"));
  $("start-update").addEventListener("click", () => command("download"));
  $("retry-update").addEventListener("click", () => {manualFeedback = true;command("check");});
  dialog.addEventListener("cancel", event => {event.preventDefault(); dismiss();});
  document.addEventListener("visibilitychange", () => {if (!document.hidden) {showUnreadChanges(); poll();}});
  $("drawer").addEventListener("close", () => {draw(current); showUnreadChanges();});
  dialog.addEventListener("close", showUnreadChanges);
  Promise.all([prefsReady, loadInstalledNotes().catch(() => {}), window.TokenStartup?.done]).then(() => {
    preferencesLoaded = true;
    changesReady = true;
    draw(current);
    showUnreadChanges();
  });
  poll();
}
