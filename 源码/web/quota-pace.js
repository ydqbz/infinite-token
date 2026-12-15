"use strict";

// Duration estimates use actual Token samples or the window's measured rate.
// The small, activity-based percentage hint is display-only.
const QuotaPace = (() => {
  const maxAge = 900;
  let snapshot = null;
  const history = new Map();
  const balances = new Map();
  let rates = new Map();
  const recentActivity = new Map();

  function observe(next, reconnecting = false) {
    recentActivity.clear();
    if (!next && reconnecting) {
      rates.clear();
      return;
    }
    if (!next || snapshot?.started !== next.started || next.second < snapshot?.second) {
      history.clear();
      balances.clear();
    }
    snapshot = next || null;
    rates = new Map();
    if (!snapshot) return;
    const now = next.second;
    for (const second of history.keys()) if (second < now - maxAge) history.delete(second);
    for (const [key, balance] of balances) {
      if (balance.stamp < now - maxAge || (balance.reset != null && balance.reset <= now)) balances.delete(key);
    }
    for (const p of next.points) {
      const totals = new Map();
      for (const m of p.models) {
        if (Number.isFinite(m.tokens) && m.tokens > 0)
          totals.set(m.source, (totals.get(m.source) || 0) + m.tokens);
      }
      const partial = p.partial || (p.second === now && next.partial);
      history.set(p.second, {totals, partial});
      if (!partial) for (const source of totals.keys())
        recentActivity.set(source,Math.max(p.second,recentActivity.get(source)??0));
    }
    if (next.partial) return;
    // Missing samples are distinct from a recorded zero. Restart the speed
    // window after a gap, for example when the app was in the background.
    const points = [...next.points].sort((a,b) => a.second-b.second);
    let start = 0;
    for (let i=1; i<points.length; i++) {
      if (points[i].second-points[i-1].second > 3) start=i;
    }
    const span = now - (points[start]?.second ?? now) + 1;
    if (span < 10 || points.length-start < span*0.7) return;
    for (const source of next.sources) {
      let tokens = 0;
      for (let i=start; i<points.length; i++) tokens += history.get(points[i].second).totals.get(source) || 0;
      rates.set(source, {speed: tokens/span, span});
    }
  }

  function percent(row, now) {
    const key = JSON.stringify([row.provider,row.window,row.origin]);
    if (row.unit !== "%" || (row.resetAt != null && row.resetAt <= now)) {
      balances.delete(key);
      return null;
    }
    const actual = {value:row.remaining, basis:"snapshot"};
    // The CLI account may differ from the App and quotas apply to model
    // groups. Never decrement every pool for a single App request.
    if (["agy","ag-app","ag-image","codex-app"].includes(row.origin) || !snapshot?.sources.includes(row.provider) || row.remaining <= 0 ||
        row.observedAt > now || now - row.observedAt > maxAge) {
      balances.delete(key);
      return actual;
    }

    // Many logs reissue the same whole percent for each response. Keep the
    // estimate between those reports, but honor precise and manual updates.
    let state = balances.get(key);
    const repeated = row.origin === "local" && Number.isInteger(row.remaining) &&
      row.observedAt > state?.stamp && row.observedAt - state.stamp <= maxAge;
    if (!state || state.raw !== row.remaining || state.reset !== row.resetAt ||
        (state.stamp !== row.observedAt && !repeated)) {
      state = {raw:row.remaining, reset:row.resetAt, through:row.observedAt, reading:actual};
      balances.set(key, state);
    }
    state.stamp = row.observedAt;

    // A repeated 60 s response, another model in the same second, an idle
    // second and a different tool never advance the estimate twice.
    let active = 0, latest = state.through;
    for (const [second, sample] of history) {
      if (second > state.through && second <= now && second >= snapshot.started &&
          !sample.partial && sample.totals.has(row.provider)) {
        active++;
        latest = Math.max(latest, second);
      }
    }
    if (!active) return state.reading;
    state.through = latest;
    const measured = Number.isFinite(row.ratePerSecond) && row.ratePerSecond > 0;
    // Token counts have no universal conversion to a subscription percentage.
    // Without a rate, limit the visual hint and never infer exhaustion from it.
    const delta = measured ? active * row.ratePerSecond : active / 100;
    // Only the source can confirm 0%. A projection reaching it needs a new reading.
    const floor = Math.max(Math.min(.01, row.remaining), measured ? 0 : row.remaining - .25);
    const value = Math.max(floor, state.reading.value - delta);
    if (value < state.reading.value || (measured && value === floor && !state.reading.atFloor)) {
      const basis = value.toFixed(2) === row.remaining.toFixed(2) ? "snapshot" : measured ? "rate" : "activity";
      state.reading = {value, basis, atFloor:measured && value === floor};
    }
    return state.reading;
  }

  function estimate(row, now) {
    const result = (label, note, seconds = null) => ({label, note, seconds});
    if (row.resetAt && row.resetAt <= now) return result("等待新快照","本窗口已到重置时间");
    if (row.observedAt > now + 5) return result("等待有效快照","快照时间晚于本机时间");
    if (now - row.observedAt > maxAge) return result("等待新快照","额度快照超过15分钟");
    if (row.remaining === 0) return result("额度已用完","最近快照余额为零",0);
    if (row.origin === "agy") return result("仅显示快照","以CLI账号的额度为准");
    if (row.origin === "codex-app") return result("仅显示快照","以Codex桌面端显示的周额度为准");
    if (row.origin === "ag-app" || row.origin === "ag-image") return result("仅显示快照","模型组共享额度，按来源记录显示");
    let speed = row.ratePerSecond, balance = row.remaining, note;
    const monitored = snapshot?.sources.includes(row.provider);
    const last = recentActivity.get(row.provider);
    const idle = !monitored || last == null || now-last >= 25 || now-snapshot.second > 5;
    if (row.unit === "Token" && monitored) {
      const rate = rates.get(row.provider);
      if (!rate || snapshot.second < now-5) return result("正在积累样本","等待同一工具的连续Token采样");
      speed = rate.speed;
      for (const [second, {totals}] of history) {
        if (second > row.observedAt && second <= now) balance -= totals.get(row.provider) || 0;
      }
      note = "按快照余额及近"+rate.span+"秒本机"+row.provider+"用量估算";
    } else {
      if (!Number.isFinite(speed)) return result("正在积累样本","需要同一窗口内间隔至少1分钟的额度记录");
      if (speed > 0 && row.unit === "%") {
        // Use the same per-source activity as the numeric readout. Elapsed
        // wall time and another tool's requests cannot reduce this balance.
        const reading = percent(row,now);
        if (reading?.atFloor) return result("等待新快照","估算已接近零，以来源确认为准");
        if (reading && reading.basis !== "activity") balance = reading.value;
      }
      note = "按最近"+Math.round(row.rateSpan/60)+"分钟的余额变化估算";
    }
    if (!(speed > 0)) return result("近期未见消耗","等待新的用量变化");
    if (balance <= 0) return result("等待新快照","估算已接近零，以来源确认为准");
    const seconds = Math.ceil(balance/speed);
    if (idle) return {...result("约"+duration(seconds),"按此前速度估算，等待"+row.provider+"新用量",seconds), idle:true};
    if (row.resetAt && now+seconds >= row.resetAt) note += " · 预计先重置";
    return result("约"+duration(seconds),note,seconds);
  }

  function duration(seconds) {
    const n = Math.max(0,Math.ceil(seconds));
    if (n < 60) return n+"秒";
    if (n < 3600) return Math.floor(n/60)+"分"+(n%60?n%60+"秒":"");
    const days = Math.floor(n/86400), hours=Math.floor(n/3600)%24, mins=Math.floor(n/60)%60;
    if (days) return days+"天"+(hours?hours+"小时":"");
    return hours+"小时"+(mins?mins+"分":"");
  }
  return {observe, estimate, percent, duration};
})();
