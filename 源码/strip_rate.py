"""Bounded display-only rate and quota state for a strip without a WebView.

Mirror web/boost.js and web/quota-pace.js. The authoritative buckets belong
to LiveMonitors: never change them or retain their model and session details.
"""

from dataclasses import dataclass
import math


MAX_AGE = 900
MAX_BALANCES = 32
MAX_GAP = 8


def _rounded(value, scale):
    # JS toFixed on positive values rounds exact ties up. Avoid a second
    # rounding of the intermediate float at e.g. 0.15 * 10.
    numerator, denominator = value.as_integer_ratio()
    return (numerator * scale + denominator // 2) // denominator


def _format_rate(value):
    if value is None:
        return "—"
    if 0 < value < .1:
        return "<0.1"
    if value < 10:
        return f"{_rounded(value, 10) / 10:g}"
    return f"{_rounded(value, 1):,}"


@dataclass(slots=True)
class _Source:
    last: int
    mass: float
    span: float
    cadence: float
    level: float
    provisional: bool


def _advance(previous, second, tokens):
    # Each tool batches independently. A first batch has no known interval.
    if previous is None:
        state = _Source(second, tokens, 15, 15, 0, True)
    else:
        state = _Source(previous.last, previous.mass, previous.span, previous.cadence,
                        previous.level, previous.provisional)
        if tokens > 0:
            interval = second - state.last
            weight = (min(.2, interval / (4 * state.span)) if state.provisional
                      else math.exp(-interval / 12))
            state.mass = state.mass * weight + tokens
            state.span = state.span * weight + interval
            state.cadence = interval + weight * (state.cadence - interval)
            state.last = second
            state.provisional = False
    quiet = second - state.last
    expected = min(20, max(3, math.ceil(state.cadence) + 1))
    stop = max(20, expected + 9)
    if quiet >= stop:
        return None, 0
    state.level += (state.mass / state.span - state.level) * .38
    fade = max(0, (quiet - expected) / (stop - expected))
    rate = state.level * (1 - .09 * min(1, quiet / expected)) * (1 - fade * fade * (3 - 2 * fade))
    return state, rate


@dataclass(slots=True)
class _Balance:
    raw: float
    reset: float | None
    stamp: float
    through: float
    value: float


class StripRate:
    def __init__(self):
        self._started = self._second = None
        self._rates = {}
        self._sources = ()
        self._active = {}
        self._balances = {}

    def update(self, frame, boost):
        """Return the latest label and up to 30 points; None marks a gap."""
        now, started = frame["second"], frame["started"]
        if self._started != started or now < self._second:
            self._rates.clear()
            self._active.clear()
            self._balances.clear()
        self._started, self._second = started, now
        self._sources = tuple(frame.get("sources", ())) if boost else ()
        if not boost:
            self._active.clear()
            self._balances.clear()
        else:
            for stamp in list(self._active):
                if stamp < now - MAX_AGE:
                    del self._active[stamp]
            for key, state in list(self._balances.items()):
                if state.stamp < now - MAX_AGE or (state.reset is not None and state.reset <= now):
                    del self._balances[key]

        # Rebuild the sampler's rolling minute from its preceding seed. This
        # handles late revisions and repeated polls in the same wall second.
        points = {p["second"]: p for p in frame["points"]}
        rates = {}
        if now - 60 in self._rates:
            rates[now - 60] = self._rates[now - 60]
        history = []
        rate = None
        for second in range(max(started, now - 59), now + 1):
            point = points.get(second, {})
            tokens = point.get("tokens")
            valid = tokens is not None and math.isfinite(tokens) and tokens >= 0
            partial = point.get("partial", second == now and frame.get("partial"))
            totals = {}
            for model in point.get("models", ()):
                amount = model.get("tokens", 0)
                if amount and amount > 0 and math.isfinite(amount):
                    name = model["source"]
                    totals[name] = totals.get(name, 0) + amount
            if boost and point:
                if totals and not (partial or (second == now and frame.get("partial"))):
                    self._active[second] = tuple(totals)
                else:
                    self._active.pop(second, None)
            if not valid:
                totals.clear()
            elif not totals and tokens:
                totals[""] = tokens
            prior = rates.get(second - 1)
            gap = 0 if valid and not partial else prior[1] + 1 if prior else MAX_GAP + 1
            rate = None
            if gap <= MAX_GAP:
                previous = prior[0] if prior else {}
                sources, rate = {}, 0
                for name in dict.fromkeys((*previous, *totals)):
                    state, amount = _advance(previous.get(name), second, totals.get(name, 0))
                    if state is not None:
                        sources[name] = state
                        rate += amount
                rates[second] = sources, gap
            if second > now - 30:
                history.append(None if gap else _rounded(rate, 1000) / 1000)
        self._rates = rates
        return {"rate": _format_rate(rate), "rateHistory": history}

    def percent(self, row, now):
        """Return (remaining, estimated). Advance at most once per active second."""
        source, origin = row["provider"], row.get("origin")
        key = (source, row["window"], origin)
        raw, stamp, reset = row["remaining"], row["observedAt"], row.get("resetAt")
        if (row.get("unit") != "%" or (reset is not None and reset <= now)
                or origin in ("agy", "ag-app", "ag-image", "codex-app")
                or source not in self._sources or raw <= 0 or not 0 <= now - stamp <= MAX_AGE):
            self._balances.pop(key, None)
            return raw, False

        # Local logs often repeat whole percentages across many responses.
        # Keep the estimate until a new balance or a new reset arrives.
        state = self._balances.get(key)
        repeated = (state and origin == "local" and int(raw) == raw
                    and 0 < stamp - state.stamp <= MAX_AGE)
        if (not state or state.raw != raw or state.reset != reset
                or (state.stamp != stamp and not repeated)):
            if state is None and len(self._balances) >= MAX_BALANCES:
                del self._balances[next(iter(self._balances))]
            state = self._balances[key] = _Balance(raw, reset, stamp, stamp, raw)
        state.stamp = stamp
        active = [s for s, names in self._active.items() if state.through < s <= now and source in names]
        if active:
            state.through = max(active)
            speed = row.get("ratePerSecond")
            measured = speed and speed > 0 and math.isfinite(speed)
            delta = len(active) * speed if measured else len(active) / 100
            # Activity alone is a hint capped at 0.25 percentage points.
            # Only an actual reading can confirm exhaustion.
            floor = max(min(.01, raw), 0 if measured else raw - .25)
            state.value = min(state.value, max(floor, state.value - delta))
        return state.value, _rounded(state.value, 100) != _rounded(raw, 100)
