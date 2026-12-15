"""Local, read-only weekly meter from the visible Windows Codex plan popup."""
import json
import os
import re
import subprocess
import time
from pathlib import Path


_WEEK = 7 * 24 * 60
_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"


def _snapshot(percent, minutes, stamp):
    if (type(percent) is not int or not 0 <= percent <= 100 or
            type(minutes) is not int or not 0 <= minutes <= _WEEK):
        raise ValueError("invalid Codex quota")
    return dict(provider="Codex", window="7天额度", unit="%", remaining=percent,
                observedAt=stamp, origin="codex-app",
                resetAt=stamp + 60 * minutes if minutes else None,
                resetEstimated=bool(minutes))


def parse_reading(raw, stamp):
    # Rigid protocol: no account information, UI text or session identifiers.
    m = re.fullmatch(rb"(\d{1,3}) (\d{1,5})\r?\n?", raw)
    if not m:
        raise ValueError("invalid Codex meter response")
    return _snapshot(int(m[1]), int(m[2]), stamp)


def read_cache(path, now):
    try:
        if path.stat().st_size > 256:
            return None
        percent, minutes, stamp = json.loads(path.read_text(encoding="utf-8"))
        if type(stamp) in (int, float) and now - _WEEK * 60 <= stamp <= now:
            return _snapshot(percent, minutes, stamp)
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return None


def write_cache(path, row):
    stamp = row["observedAt"]
    minutes = round((row["resetAt"] - stamp) / 60) if row["resetAt"] else 0
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps([row["remaining"], minutes, stamp], allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def with_panel(logged, panel, now):
    """Don't carry a prior reset or burn rate across a plan or cycle change."""
    if not panel or not 0 <= now - panel["observedAt"] < _WEEK * 60:
        return logged
    def weekly(row):
        return row["provider"] == "Codex" and row["window"] == "7天额度"
    if any(weekly(r) and r["observedAt"] >= panel["observedAt"] for r in logged):
        return logged
    return [r for r in logged if not weekly(r)] + [panel]


def _foreground():
    # The package identity is supplied by Windows. A renamed executable (the
    # installed desktop app may be ChatGPT.exe) isn't proof of a Codex client.
    import ctypes as c
    user, kernel = c.windll.user32, c.windll.kernel32
    user.GetForegroundWindow.restype = c.c_void_p
    window = user.GetForegroundWindow()
    pid = c.c_ulong()
    if not window or not user.GetWindowThreadProcessId(c.c_void_p(window), c.byref(pid)):
        return None
    kernel.OpenProcess.restype = c.c_void_p
    process = kernel.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    try:
        name = c.create_unicode_buffer(128)
        length = c.c_uint(len(name))
        if kernel.GetPackageFamilyName(c.c_void_p(process), c.byref(length), name) == 0 and name.value == _FAMILY:
            return pid.value
    finally:
        kernel.CloseHandle(c.c_void_p(process))
    return None


def watch(stop, update):
    helper = Path(__file__).resolve().parent / "native-host" / "InfiniteToken.Codex.exe"
    if os.name != "nt" or not helper.is_file():
        return
    delay = 0
    while not stop.wait(delay):
        delay = .75
        try:
            pid = _foreground()
            if pid is None:
                continue
            result = subprocess.run([helper, str(pid), str(os.getpid())], cwd=helper.parent,
                                    stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=33, check=True)
            if result.stdout and not stop.is_set():
                update(parse_reading(result.stdout, time.time()))
                delay = 5
        except (OSError, ValueError, subprocess.SubprocessError):
            delay = 10
