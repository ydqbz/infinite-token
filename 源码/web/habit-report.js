"use strict";
const HabitReport = (function() {
  let request;
  function dropdown(key, values, selected, label) {
    const items = new Set([...values, selected].filter(Boolean));
    return `<select data-habit-filter="${key}" aria-label="${label}"><option value="">${label}</option>` +
      [...items].map(v => `<option value="${esc(v)}"${v === selected ? ' selected' : ''}>${esc(v)}</option>`).join('') + '</select>';
  }

  function summary(data) {
    const old = data.previous;
    const metrics = [
      ["Token用量", data.totalTokens, old.tokens, ""],
      ["用量记录", data.totalRecords, old.records, "条"],
      ["活跃天数", data.activeDays, old.activeDays, "天"]
    ];
    const tiles = metrics.map(([label, now, before, unit]) => {
      const change = now - before;
      const delta = before === 0 && now > 0 ? "上期为0" : change === 0 ? "与上期持平" :
        `较上期${change > 0 ? "+" : "−"}${unit ? fmt(Math.abs(change)) + unit : shortValue(Math.abs(change))}`;
      return `<div><span>${label}</span><strong title="${fmt(now)}${unit}">${unit ? fmt(now) : shortValue(now)}<small>${unit}</small></strong><small>${delta}</small></div>`;
    }).join("");
    return `<section class="panel panel-inner habit-summary"><header class="panel-header"><h2>个人用量报告</h2><div class="habit-filters"><select data-habit-filter="habitDays" aria-label="报告周期">${[7,30].map(n => `<option value="${n}"${n === data.dates.length ? ' selected' : ''}>近${n}天</option>`).join("")}</select>${dropdown("habitSource", data.sources, prefs.habitSource, "全部工具")}${dropdown("habitModel", data.modelOptions, prefs.habitModel, "全部模型")}</div></header>
      <p>${esc(data.dates[0])} 至 ${esc(data.dates.at(-1))} <span>· 上期 ${esc(old.start)} 至 ${esc(old.end)}</span></p><div class="habit-metrics">${tiles}</div></section>`;
  }

  function heatmap(data) {
    const weekdays = ["周一","周二","周三","周四","周五","周六","周日"];
    const grouped = data.dates.length > 7;
    const labels = grouped ? weekdays : data.dates.map(d => d.slice(5));
    const buckets = labels.map(() => Array(12).fill(0));
    const hours = Array(12).fill(0);
    data.heat.forEach((row, i) => {
      const index = grouped ? (new Date(data.dates[i] + "T12:00:00Z").getUTCDay() + 6) % 7 : i;
      row.forEach((n, h) => {buckets[index][h] += n; hours[h] += n;});
    });
    const busiest = Math.max(...hours), slot = hours.indexOf(busiest), peak = Math.max(1,...buckets.flat());
    const hour = h => String(h * 2).padStart(2,"0") + ":00";
    const title = busiest ? `${hour(slot)}–${hour(slot+1)}` : "暂无时段记录";
    const cells = buckets.map((row,i) => `<small>${labels[i]}</small>` + row.map((n,h) => {
      const note = `${labels[i]} ${hour(h)}–${hour(h+1)} · ${fmt(n)}条记录`;
      return `<button type="button" class="si-cell" data-si-cell="${esc(note)}" aria-label="${esc(note)}" title="${esc(note)}" style="--level:${n ? Math.round(20+80*Math.sqrt(n/peak)) : 0}%"></button>`;
    }).join("")).join("");
    return `<section class="panel panel-inner"><header class="panel-header"><h2>常用时段</h2><small>北京时间</small></header><div class="si-peak">${title}</div><p>${busiest ? `最密集的两小时，共${fmt(busiest)}条记录` : "本期没有带时间的记录"}${grouped ? " · 按星期汇总" : ""}</p><div class="si-heat"><span></span>${hours.map((_,i) => `<small>${hour(i).slice(0,2)}</small>`).join("")}${cells}</div><output class="si-heat-note" aria-live="polite">点选时段可查看记录数。</output></section>`;
  }

  function ranking(data) {
    let ranked = data.models.slice(0,6).map(r => {
      const share = data.totalTokens ? r.tokens/data.totalTokens*100 : 0;
      return `<li><span>${esc(r.model)}</span><b title="${fmt(r.tokens)} Token">${shortValue(r.tokens)} · ${share.toFixed(1)}%</b><i style="--fill:${share}%"></i></li>`;
    }).join("");
    const peak = data.peakTime == null ? "" : new Intl.DateTimeFormat("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"}).format(data.peakTime*1000);
    return `<section class="panel panel-inner"><header class="panel-header"><h2>常用模型</h2><small>按Token占比 · 前6项</small></header>${ranked ? `<ol class="si-ranking">${ranked}</ol>` : '<p>所选范围暂无模型用量记录。</p>'}<div class="habit-concurrency"><span>同秒记录模型峰值</span><b>${fmt(data.sameSecondModels)}个</b></div>${peak ? `<p>${esc(peak)} · 按计量记录时间统计</p>` : ''}</section>`;
  }

  function target(week) {
    const amount = Number(prefs.weeklyTokenGoal) || 0;
    const percentage = amount ? week.tokens/amount*100 : 0;
    return `<section class="panel panel-inner habit-goal"><header class="panel-header"><h2>每周Token目标</h2><small>全部工具与模型</small></header><p>${esc(week.start)} 至 ${esc(week.through)} · 本周截至今天</p>
      <div class="habit-metrics"><div><span>本周用量</span><strong title="${fmt(week.tokens)}">${shortValue(week.tokens)}</strong></div><div><span>本周日均</span><strong title="本周用量除以已过${week.elapsedDays}个自然日">${shortValue(Math.round(week.tokens/week.elapsedDays))}</strong></div></div>
      ${amount ? `<label class="habit-target-status">目标 ${fmt(amount)} Token <strong>${percentage.toLocaleString("zh-CN",{maximumFractionDigits:1})}%</strong><progress value="${Math.min(week.tokens,amount)}" max="${amount}"></progress></label>` : ''}
      <details class="habit-goal-editor"><summary>${amount ? '调整目标' : '设定每周目标'}</summary><form data-habit-goal><label>每周Token数<input name="goal" type="number" inputmode="numeric" min="1" max="1000000000000000" step="1" required value="${amount || ''}"></label><button class="si-primary" type="submit">保存目标</button>${amount ? '<button class="link-btn" type="button" data-habit-remove>移除目标</button>' : ''}</form></details></section>`;
  }

  function mount(el, enabled) {
    if (!enabled) {
      request = null;
      delete el.dataset.key;
      el.innerHTML = '<section class="panel panel-inner"><h2>使用习惯统计已关闭</h2><button data-si-nav="settings" class="link-btn">前往设置 ↗</button></section>';
      return;
    }
    const params = new URLSearchParams({date:state.date||localDate(),days:prefs.habitDays||7,source:prefs.habitSource||"",model:prefs.habitModel||""});
    const key = `${params}|${state.data?.status?.updated||""}|${localDate()}`;
    if (el.dataset.key === key) return;
    el.dataset.key = key;
    if (!request || request.key !== key) request = {key,promise:prefWriteQueue.then(() => get("/api/habits?" + params))};
    request.promise.then(data => {
      if (!el.isConnected || el.dataset.key !== key) return;
      if (!data.enabled) {mount(el,false);return;}
      const editor = el.querySelector(".habit-goal-editor[open]");
      const pending = editor?.querySelector("input")?.value;
      const focus = el.contains(document.activeElement) ? focusKey(document.activeElement) : "";
      el.innerHTML = `<div class="si-panels habit-report">${summary(data)}${heatmap(data)}${ranking(data)}${target(data.week)}</div>`;
      el.week = data.week;
      if (editor) {el.querySelector(".habit-goal-editor").open = true;el.querySelector("input[name=goal]").value=pending;}
      if (focus) el.querySelector(focus)?.focus({preventScroll:true});
    }).catch(() => {
      if (!el.isConnected || el.dataset.key !== key) return;
      request = null;
      delete el.dataset.key;
      el.innerHTML = '<section class="panel empty">使用习惯读取失败。<button type="button" data-si-retry>重试</button></section>';
    });
  }

  document.addEventListener("change", event => {
    const key = event.target.dataset.habitFilter;
    if (!key) return;
    const changes = {[key]:key === "habitDays" ? Number(event.target.value) : event.target.value};
    if (key === "habitSource") changes.habitModel = "";
    savePreference(changes);
    mount(event.target.closest("[data-si-habits]"), true);
  });
  function setGoal(node, value) {
    savePreference({weeklyTokenGoal:value});
    const card = node.closest(".habit-goal");
    card.outerHTML = target(node.closest("[data-si-habits]").week);
    document.querySelector(".habit-goal-editor summary")?.focus({preventScroll:true});
  }
  document.addEventListener("submit", event => {
    if (!event.target.matches("[data-habit-goal]")) return;
    event.preventDefault();
    const value = Number(new FormData(event.target).get("goal"));
    if (Number.isSafeInteger(value) && value > 0 && value <= 1e15) setGoal(event.target,value);
  });
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-habit-remove]");
    if (button) setGoal(button,0);
  });
  return {mount};
})();
