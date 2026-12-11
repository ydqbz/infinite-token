"use strict";

// Token rates come from observed usage of the matching tool. All other units
// use changes to the balance of this specific subscription window.
const QuotaPace = (() => {
  const maxAge = 900;
  let snapshot = null;
  const history = new Map();
  let rates = new Map();

  function observe(next) {
    if (!next || snapshot?.started !== next.started || next.second < snapshot?.second)
      history.clear();
    snapshot = next || null;
    rates = new Map();
    if (!snapshot) return;
    const now = next.second;
    for (const second of history.keys()) if (second < now - maxAge) history.delete(second);
    for (const p of next.points) {
      const totals = new Map();
      for (const m of p.models) totals.set(m.source, (totals.get(m.source) || 0) + m.tokens);
      history.set(p.second, totals);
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
      for (let i=start; i<points.length; i++) tokens += history.get(points[i].second).get(source) || 0;
      rates.set(source, {speed: tokens/span, span});
    }
  }

  function estimate(row, now) {
    const result = (label, note, seconds = null) => ({label, note, seconds});
    if (row.resetAt && row.resetAt <= now) return result("等待新快照","本窗口已到重置时间");
    if (row.observedAt > now + 5) return result("等待有效快照","快照时间晚于本机时间");
    if (now - row.observedAt > maxAge) return result("等待新快照","额度快照超过15分钟");
    if (row.remaining === 0) return result("额度已用完","最近快照余额为零",0);
    let speed = row.ratePerSecond, balance = row.remaining, note;
    if (row.unit === "Token" && snapshot?.sources.includes(row.provider)) {
      const rate = rates.get(row.provider);
      if (!rate || snapshot.second < now-5) return result("正在积累样本","等待同一工具的连续Token采样");
      speed = rate.speed;
      for (const [second, totals] of history) {
        if (second > row.observedAt && second <= now) balance -= totals.get(row.provider) || 0;
      }
      note = "按快照余额及近"+rate.span+"秒本机"+row.provider+"用量估算";
    } else {
      if (!Number.isFinite(speed)) return result("正在积累样本","需要同一窗口内间隔至少1分钟的额度记录");
      balance -= speed*Math.max(0,now-row.observedAt);
      note = "按最近"+Math.round(row.rateSpan/60)+"分钟的"+row.unit+"余额变化估算";
    }
    if (!(speed > 0)) return result("近期未见消耗","等待新的用量变化");
    if (balance <= 0) return result("预计已用完","等待来源确认剩余额度",0);
    const seconds = Math.ceil(balance/speed);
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
  return {observe, estimate, duration};
})();
