"""Small, bounded native strip projection while the WebView is unloaded.

Use the same quota windows and ledger roll-up as the dashboard. The native
bridge only needs display fields, never account details or conversation text.
"""
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP
import math
import re
import sqlite3
import time
import unicodedata

import desktop_activity
from insights import BASE_PROVIDERS
from ledger import ZONE


_WEEK = re.compile(r"(?:7天|每周|周|一周)(?:额度|限额)?")
_FIVE = re.compile(r"(?:5|五)小时(?:额度|限额)?")
_ORIGINS = {"manual": "手动", "agy": "CLI", "codex-app": "桌面", "ag-app": "桌面", "ag-image": "截图"}
_FACES = {"light": ("#f2f1f6", "#f9f8fb"), "dark": ("#19171d", "#252229")}
_ERRORS = (OSError, sqlite3.Error, ValueError)


def _clean(value, limit=40, units=56):
    # StripReading.Valid counts UTF-16 code units, including surrogate pairs.
    text = "".join(c for c in (value or "") if unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"})
    return text[:limit].encode("utf-16-le")[:units * 2].decode("utf-16-le", "ignore")


def _fixed(n, digits):
    # Match JS Number.toFixed, including ties on the exact binary value.
    return Decimal(n).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def _short(n):
    if n < 10000:
        return f"{n:,}"
    div, suffix = (100000000, "亿") if n >= 100000000 else (10000, "万")
    return str(_fixed(n / div, 1)).removesuffix(".0") + suffix


def _cost(row):
    if not row:
        return "—"
    if not row["tokens"]:
        return "$0.00"
    if not row["pricedTokens"]:
        return "待计价"
    prefix = "小计 " if row["pricedTokens"] < row["tokens"] else ""
    n = row["cost"]
    rounded = Decimal(str(n)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return prefix + ("<$0.01" if 0 < n < .01 else "$" + f"{rounded:,.2f}")


def _reset(row, now):
    if row.get("resetAt") is None or row["resetAt"] <= now:
        return ""
    minutes = math.ceil((row["resetAt"] - now) / 60)
    days, rem = divmod(minutes, 1440)
    hours, minutes = divmod(rem, 60)
    text = f"{days}天" if days else ""
    if hours:
        text += f"{hours}小时"
    if minutes and not days:
        text += f"{minutes}分"
    return ("约" if row.get("resetEstimated") else "") + text + "后重置"


def _period(row):
    return row["window"].split(" · ")[-1]


def _pool(row):
    return row.get("sharedGroup") or row["window"].rpartition(" · ")[0]


def _visible(row, now, weekly):
    short = _period(row) == "5小时额度"
    reset = row.get("resetAt")
    expiry = reset if reset is not None else row["observedAt"] + (18000 if short else 604800)
    if row["origin"] in ("ag-app", "ag-image"):
        return expiry > now
    if row["origin"] == "codex-app" and reset is None and expiry <= now:
        return False
    if row["provider"] != "Codex":
        return True
    if weekly:
        return bool(_WEEK.fullmatch(_period(row)))
    return not (short and row["origin"] == "local" and expiry <= now)


def _valid(row, now):
    return (row["unit"] == "%" and math.isfinite(row["remaining"]) and row["observedAt"] <= now + 5
            and (row.get("resetAt") is None or row["resetAt"] > now))


def _providers(rows, now, weekly, providers):
    def rank(row):
        reset = row.get("resetAt")
        expired = reset is not None and reset <= now
        return expired, reset if reset and not expired else math.inf, -row["observedAt"]

    # When two snapshots have identical timestamps, the original provider
    # order breaks the tie. Manual rows can arrive before the local readings.
    by_tool = {name: [] for name in providers}
    for row in rows:
        if _visible(row, now, weekly):
            by_tool.setdefault(row["provider"], []).append(row)
    for items in by_tool.values():
        items.sort(key=rank)
    populated = [(name, items) for name, items in by_tool.items() if items]
    return dict(sorted(populated, key=lambda pair: rank(pair[1][0])))


def _ordered(rows, now, cycle, ag_models):
    """Select the pool before choosing a window or truncating to two rows."""
    rows = [r for r in rows if r["unit"] == "%" and r["observedAt"] <= now + 5]
    fixed = {"week": _WEEK, "five": _FIVE}.get(cycle)
    group = ""
    if ag_models:
        if all(m.startswith("gemini") for m in ag_models):
            group = "Gemini"
        elif all(m.startswith(("claude", "gpt")) for m in ag_models):
            group = "Claude与GPT"
        scoped = [r for r in rows if group and (_pool(r) if fixed else r.get("sharedGroup")) == group]
        if any(_valid(r, now) for r in scoped) or (fixed and group and any(map(_pool, rows))):
            rows = scoped
    live = sorted((r for r in rows if _valid(r, now)), key=lambda r: r["remaining"])
    if not fixed:
        return (live + [r for r in rows if not _valid(r, now)])[:2], group

    selected = next((r for r in live if fixed.fullmatch(_period(r))), None)
    if live:
        group = _pool(selected or live[0])
    rest = [r for r in live if not fixed.fullmatch(_period(r)) and _pool(r) == group]
    alternate = _FIVE if cycle == "week" else _WEEK
    other = next((r for r in rest if alternate.fullmatch(_period(r))), None)
    return [selected] + ([other or rest[0]] if rest else []), group


def _quota(name, rows, cycle, models, now, issue, pace):
    ag = [m.lower() for tool, m in models if tool == name] if name == "Antigravity" else []
    selected, pool = _ordered(rows, now, cycle, ag)
    windows = []
    for row in selected:
        if row is None:
            windows.append(dict(period="7天" if cycle == "week" else "5小时", value="—", reset="",
                                sharedGroup=_clean(pool), missing=True, stale=False))
            continue
        active = _valid(row, now)
        old = now - row["observedAt"] > 900
        stale = active and old and name == "Codex" and row["origin"] in ("codex-app", "local")
        value = "—"
        if active:
            n, estimated = row["remaining"], False
            if pace is not None and row["origin"] not in ("ag-app", "ag-image", "agy", "codex-app"):
                n, estimated = pace.percent(row, now)
            value = ("≈" if estimated else "") + str(_fixed(n, 2)) + "%"
        sync = ""
        if stale:
            stamp = dt.datetime.fromtimestamp(row["observedAt"], ZONE)
            sync = stamp.strftime("%H:%M" if stamp.date() == dt.datetime.fromtimestamp(now, ZONE).date() else "%m/%d %H:%M")
        windows.append(dict(period=_clean(row["window"]).removesuffix("额度") or "订阅", value=value,
                            reset=_reset(row, now), sharedGroup=_clean(row.get("sharedGroup")),
                            stale=stale, syncTime=sync, aged=bool(issue or old)))
    first = selected[0] if selected else None
    provider = name + (" · " + windows[0]["period"] if windows else "")
    stamp = ""
    if first:
        origin = _ORIGINS.get(first["origin"], "快照")
        stamp = origin + " " + dt.datetime.fromtimestamp(first["observedAt"], ZONE).strftime("%m/%d %H:%M")
        if now - first["observedAt"] > 900:
            stamp += " · 较早"
            provider += " · 旧快照"
    freshness = "读取失败 · " + (stamp or "请刷新") if issue else stamp or "暂无额度快照"
    return dict(sourceName=name, windows=windows, quota=windows[0]["value"] if windows else "—",
                provider=_clean(provider, units=48), freshness=freshness)


def _caption(opts, side, source, windows, signal):
    metric, mode = opts.get(side), opts.get(side+"Caption", "auto")
    index = int(metric == "second")
    row = windows[index] if len(windows) > index else {}
    group = row.get("sharedGroup") or row.get("period", "")
    name = "Claude" if source == "Claude Code" else source
    if source == "Antigravity":
        name = "Gemini" if "Gemini" in group else "Claude/GPT" if "Claude" in group else name
    if mode == "name":
        return name
    if mode == "custom":
        tag = _clean(opts.get(side+"Text"), 6).strip()
    elif mode == "status":
        if signal.get("waiting"):
            tag = "待授权" if any(s.startswith("待授权") for s in signal.get("details", ())) else "待回复"
        else:
            tag = "运行中" if signal.get("running") else "已完成" if signal.get("completed") else "空闲"
    elif mode == "reset":
        reset = row.get("reset", "")
        tag = "未知" if "重置时间" in reset else reset.removesuffix("后重置").replace("小时", "时") or "暂无"
    elif metric in ("tokens", "cost"):
        tag = "今日"
    elif metric == "reset":
        tag = "重置"
    else:
        tag = row.get("period", "").split("·")[-1].strip() or ("次期" if index else "额度")
    if not tag:
        return name
    label = name + " · " + tag
    width = sum(.3 if c in " .·" else 1 if c in "mMwW" else .56 if "a" <= c <= "z" or "0" <= c <= "9"
                else .75 if "A" <= c <= "Z" else 1.45 if unicodedata.category(c) == "So" else 1 for c in label)
    if width <= 7.5:
        return label
    return _clean(name + " " + tag, 56) if mode == "auto" else tag


def _active(frame, now):
    seen = {}
    for point in frame.get("points", ()):
        if point["second"] <= int(now) - 60:
            continue
        for item in point.get("models", ()):
            if item.get("source") in BASE_PROVIDERS and item.get("model") and item.get("tokens", 0) > 0:
                seen[item["source"], item["model"]] = point["second"]
    return sorted(seen, key=seen.get, reverse=True)


def _model(models, tool, index=0):
    names = [m for t, m in models if t == tool]
    if len(names) <= index or not re.fullmatch(r"[\w .()+-]{1,100}", names[index]):
        return ""
    return _clean(names[index])


def _signal(signals, name):
    # Only the public counts and de-identified labels belong on the strip.
    src = signals.get(name, {})
    result = {k: src[k] for k in ("running", "waiting", "completed", "askId", "doneId") if k in src}
    if "details" in src:
        result["details"] = [_clean(v, 56) for v in src["details"][:3]]
    return result


class StripData:
    """One instance per local desktop. The caller serializes read requests."""
    def __init__(self, server):
        self.server = server
        self.main = self.peer = ""
        self.pace = None
        self.prefs = {}
        self.providers = BASE_PROVIDERS
        self.windows = []
        self.issue = False
        self.refresh_at = self.retry_at = 0
        self.key = None
        self.rollup = {}

    def _pair(self, opts, groups, models, signals, now):
        wanted, other = opts.get("tool", "auto"), opts.get("peer", "auto")
        engaged = [name for name in signals if name in BASE_PROVIDERS and opts.get("signals", True)]
        names = list(dict.fromkeys(engaged + [source for source, _ in models]))

        def candidates(exclude):
            return [n for n in engaged if n != exclude] or [n for n in names if n != exclude]

        if wanted == "auto":
            preferred = next((n for n, rows in groups.items() if any(_valid(r, now) for r in rows)), "Codex")
            choices = names if other == "auto" and len(engaged) < 2 else candidates(other)
            if choices:
                wanted = self.main if self.main in choices else preferred if preferred in choices else choices[0]
            else:
                wanted = preferred if preferred != other else "Antigravity" if other == "Codex" else "Codex"
        if other == "auto":
            choices = candidates(wanted)
            other = self.peer if self.peer in choices else next(iter(choices), "")
        self.main = _clean(wanted)
        self.peer = other if other != wanted and other in BASE_PROVIDERS else ""

    def _activity(self, opts, day, force):
        peer = self.peer if self.peer and opts.get("dualRight") in ("cost", "tokens") else None
        ledger = self.server.ledger
        key = (day, self.main, peer, ledger.change_id)
        if force or key != self.key and time.monotonic() >= self.retry_at:
            try:
                self.rollup = desktop_activity.activity(ledger, self.main, today=day, peer=peer, include_totals=True)
                self.key, self.retry_at = key, 0
            except _ERRORS:
                self.key, self.rollup, self.retry_at = None, {}, time.monotonic() + 15
        return self.rollup

    def read(self, options, frame, boost, force=False):
        if force or time.monotonic() >= self.refresh_at:
            self.prefs = self.server.preferences.get()
            try:
                snapshot = self.server.insights.quotas(force=force)
                self.providers = snapshot.get("providers", BASE_PROVIDERS)
                self.windows, self.issue = snapshot["windows"], bool(snapshot.get("warning"))
            except _ERRORS:
                self.issue = True
            self.refresh_at = time.monotonic() + 5

        now = time.time()
        groups = _providers(self.windows, now, self.prefs.get("codexWeeklyOnly") is True, self.providers)
        models = _active(frame, now)
        signals = frame.get("activity", {}) if now - frame.get("second", 0) <= 5 else {}
        self._pair(options, groups, models, signals, now)

        def quota(name, side):
            cycle = options.get(side+"Period", "auto") if self.peer and options.get(side) != "second" else "auto"
            return _quota(name, groups.get(name, []), cycle, models, now, self.issue, self.pace if boost else None)

        out = quota(self.main, "dualLeft")
        peer = quota(self.peer, "dualRight") if self.peer else {}
        peer_rows = peer.get("windows", [])
        alt = peer_rows[0] if peer_rows else {}
        activity, other = _signal(signals, self.main), _signal(signals, self.peer)
        names = [m.lower() for tool, m in models if tool == self.main]
        shared = (not self.peer and options.get("peer") != "none" and len(names) > 1 and bool(out["windows"]) and
                  (self.main in ("Codex", "Claude Code") or self.main == "Antigravity" and
                   (all(n.startswith("gemini") for n in names) or all(n.startswith(("claude", "gpt")) for n in names))))
        out.update(peerName=self.peer, peerWindows=peer_rows, peerFreshness=peer.get("freshness", ""),
                   leftLabel=_caption(options, "dualLeft", self.main, out["windows"], activity) if self.peer else "",
                   rightLabel=_caption(options, "dualRight", self.peer, peer_rows, other) if self.peer else "",
                   activity=activity, peerActivity=other, shared=shared, mainModel=_model(models, self.main),
                   peerModel=_model(models, self.main, 1) if shared else _model(models, self.peer),
                   peerQuota=alt.get("value", "—"), peerReset=alt.get("reset", ""), peerPeriod=alt.get("period", ""))

        info = self._activity(options, dt.datetime.fromtimestamp(now, ZONE).date(), force)
        for key, label, cost in (("today", "toolTokens", "toolCost"), ("peerToday", "peerTokens", "peerCost"),
                                 ("todayTotals", "today", "cost")):
            row = info.get(key)
            out[label] = _short(row["tokens"]) if row else "—"
            out[cost] = _cost(row)
        week = info.get("week", [])
        out.update(week=week, weekSum=_short(sum(week)) if week else "—",
                   recent=[dict(model=_clean(s["model"]) or "未知模型", time=s["time"], tokens=_short(s["tokens"]))
                           for s in info.get("recent", ())[:3]])

        def color(key, default):
            value = self.prefs.get(key)
            return value if isinstance(value, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", value) else default

        theme = (color("themeBg", "#111315"), color("themePanel", "#191c1f"))
        bg, panel = _FACES.get(options.get("face"), theme)
        out.update(bg=bg, panel=panel, accent=color("themeAccent", "#9f2942"), boost=bool(boost),
                   reduced=self.prefs.get("reduceMotion") is True, rate="—", rateHistory=[])
        return out
