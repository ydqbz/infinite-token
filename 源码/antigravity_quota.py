"""Antigravity quota snapshots from the visible usage panel or the official CLI.

The App's generation log measures tokens, not an account's remaining balance.
See https://antigravity.google/docs/cli/commands/usage/ and
https://antigravity.google/docs/getting-started/ for the official command and path.
"""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata


def cli_path():
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local or not Path(local).is_absolute() or local.startswith("\\\\"):
        return None
    binary = Path(local) / "agy/bin/agy.exe"
    try:
        if binary.is_file() and binary.resolve(strict=True) == binary:
            return binary
    except (RuntimeError, OSError):
        pass
    return None


def _powershell():
    import ctypes
    system = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        raise OSError
    return Path(system.value) / "WindowsPowerShell/v1.0/powershell.exe"


# Run in a trusted working directory. Neither argv nor the executable path can
# be supplied by the HTTP request. Check Authenticode before invoking any CLI.
_VERIFY = r"""
$ErrorActionPreference='Stop'
$env:PSModulePath=$PSHOME+'\Modules'
$s=Get-AuthenticodeSignature -LiteralPath $env:INFINITE_TOKEN_AGY
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.GetNameInfo('SimpleName',$false) -ne 'Google LLC') {exit 1}
"""


def _query(exe):
    ps = _powershell()
    kwargs = dict(cwd=ps.parent, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                  stdout=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    before = exe.stat()
    result = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _VERIFY],
                            env={**os.environ, "INFINITE_TOKEN_AGY": str(exe)}, timeout=8, **kwargs)
    if result.returncode:
        raise ValueError("未通过Google数字签名校验，未运行CLI。")

    def run(*args):
        current = exe.stat()
        if not os.path.samestat(before, current) or current.st_mtime_ns != before.st_mtime_ns:
            raise ValueError("CLI文件已变化，请重新查询。")
        return subprocess.run([exe, *args], timeout=12, check=True, **kwargs).stdout

    version = re.search(rb"\b[vV]?(\d{1,4})\.(\d{1,4})\.(\d{1,4})\b", run("--version"))
    if not version or tuple(map(int, version.groups())) < (1, 5, 22):
        raise ValueError("请升级到Antigravity CLI v1.5.22或更高版本。")
    return run("usage", "--json")


def parse_snapshot(raw, now):
    """Only accept the CLI's structured usage envelope, never the free-text response."""
    if len(raw) > 512 * 1024:
        return []
    try:
        body = json.loads(raw)
    except (UnicodeError, ValueError, RecursionError):
        return []
    if not isinstance(body, dict) or body.get("status") != "SUCCESS":
        return []
    command = body.get("command")
    if not isinstance(command, dict) or command.get("name") != "usage":
        return []
    data = command.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return []
    rows = {}
    for group in data["groups"][:24]:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        name = group.get("name")
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 64 or not name.isprintable():
            continue
        name = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude与GPT"}.get(name, name.strip())
        for bucket in group["buckets"][:12]:
            if not isinstance(bucket, dict) or bucket.get("window") not in ("5h", "weekly"):
                continue
            fraction = bucket.get("remaining_fraction")
            if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
                continue
            try:
                reset = dt.datetime.fromisoformat(str(bucket.get("reset_time")).replace("Z", "+00:00"))
                if reset.tzinfo is None or reset.timestamp() <= now:
                    continue
            except (ValueError, OverflowError, OSError):
                continue
            label = name + (" · 5小时额度" if bucket["window"] == "5h" else " · 7天额度")
            row = dict(provider="Antigravity", window=label, sharedGroup=name, remaining=round(100 * fraction, 3),
                       origin="agy", unit="%", observedAt=now, resetAt=reset.timestamp())
            if rows.setdefault(label, row) != row:
                return []  # Never conflate two pools with the same label.
    return list(rows.values())


# The Windows app names the *pool*, not the currently selected model. Only
# parse a complete Gemini section with two explicitly remaining percentages.
_HEADER = re.compile(r"gemini(?:模型|models?)")
_LABEL = re.compile(r"(每周限额|每周上限|weeklylimit|5小时限额|5小时上限|5-?hourlimit)")
_REMAINING = re.compile(r"([0-9]{1,3}(?:\.[0-9]{1,2})?)%(?:剩余|remaining|left)|"
                        r"(?:剩余|remaining)([0-9]{1,3}(?:\.[0-9]{1,2})?)%")
_DURATION = re.compile(
    r"(?:(?P<days>[0-9])(?:天|days?|d))?"
    r"(?:(?P<hours>[0-9]{1,2})(?:小时|hours?|hrs?|h))?"
    r"(?:(?P<minutes>[0-9]{1,2})(?:分钟?|minutes?|mins?|m))?")
_WINDOWS = {"Gemini · 7天额度": 7 * 86400, "Gemini · 5小时额度": 5 * 3600}


def _delay(text, limit):
    # The desktop panel omits a reset when no cycle is active, and rounds
    # relative times. Never fill in a reset based on the nominal window.
    if text.startswith("resetsin"):
        text = text.removeprefix("resetsin")
    elif "后重置" in text or "后置" in text:
        # Windows OCR can omit 重 and see the small progress ring as O.
        text = re.split("后重?置", text, maxsplit=1)[0]
        suffix = re.search(r"[0-9天小时分钟]+$", text)
        if not suffix:
            return None
        text = suffix[0]
    else:
        return None
    match = _DURATION.fullmatch(text)
    if not match:
        return None
    days, hours, minutes = (int(num or 0) for num in match.groups())
    delay = ((days * 24 + hours) * 60 + minutes) * 60
    return delay if 0 < delay <= limit and minutes < 60 else None


def parse_panel(text, observed_at, origin="ag-app"):
    """Read only the two metering fields. Never return screenshots, raw text or plan details."""
    if (origin not in ("ag-app", "ag-image") or not isinstance(text, str) or len(text) > 16384
            or type(observed_at) not in (int, float) or not 0 < observed_at < 1e11):
        return []
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()
    header = _HEADER.split(compact)
    if len(header) != 2:
        return []
    section = header[1]
    labels = list(_LABEL.finditer(section))
    if len(labels) != 2 or labels[0].start() > 96 or labels[1].start() > 256:
        return []
    rows = {}
    for index, label in enumerate(labels):
        window = "Gemini · 5小时额度" if label[0].startswith("5") else "Gemini · 7天额度"
        end = labels[1].start() if index == 0 else label.end() + 96
        field = section[label.end():end]
        match = _REMAINING.match(field)
        if not match or window in rows:
            return []
        value = float(match[1] or match[2])
        if value > 100:
            return []
        delay = _delay(field[match.end():], _WINDOWS[window])
        rows[window] = _panel_row(window, value, observed_at, observed_at + delay if delay else None, origin)
    return [rows[window] for window in _WINDOWS]


def _panel_row(window, value, observed, reset, origin):
    return dict(provider="Antigravity", window=window, unit="%", remaining=value, sharedGroup="Gemini",
                observedAt=observed, resetAt=reset, resetEstimated=reset is not None, origin=origin)


def read_cache(path, now):
    """Restore a single consistent observation, rebuilding public fields from a strict allowlist."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return []
        doc = json.loads(raw)
        stamp, origin = doc["observedAt"], doc["origin"]
        if (type(stamp) not in (int, float) or not 0 < stamp <= now
                or origin not in ("ag-app", "ag-image")):
            return []
        rows = []
        for window, limit in _WINDOWS.items():
            amount, reset = doc[window]
            if type(amount) not in (int, float) or not 0 <= amount <= 100:
                return []
            if reset is not None and (type(reset) not in (int, float) or not stamp < reset <= stamp + limit):
                return []
            rows.append(_panel_row(window, amount, stamp, reset, origin))
        return rows
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return []


def write_cache(path, rows):
    doc = dict(observedAt=rows[0]["observedAt"], origin=rows[0]["origin"])
    doc.update({r["window"]: [r["remaining"], r["resetAt"]] for r in rows})
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(doc, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def active_panel(rows, now):
    return [r for r in rows if r["observedAt"] <= now < (r["resetAt"] or r["observedAt"] + _WINDOWS[r["window"]])]


def app_paths():
    """Official desktop install locations only, never a PATH search or a request-supplied binary."""
    if os.name != "nt":
        return set()
    found = set()
    for key, folder in (("LOCALAPPDATA", "Programs"), ("ProgramFiles", "")):
        base = os.environ.get(key, "")
        if not base or base.startswith("\\") or not Path(base).is_absolute():
            continue
        for name in ("Antigravity", "Google Antigravity"):
            path = Path(base) / folder / name / (name + ".exe")
            try:
                if path.is_file() and path.resolve(strict=True) == path:
                    found.add(path)
            except (OSError, RuntimeError):
                continue
    return found


def _foreground(paths):
    """No UI access: only match the foreground process's executable path."""
    import ctypes as c
    kernel, user = c.windll.kernel32, c.windll.user32
    user.GetForegroundWindow.restype = c.c_void_p
    window = user.GetForegroundWindow()
    if not window:
        return None
    pid = c.c_ulong()
    user.GetWindowThreadProcessId(c.c_void_p(window), c.byref(pid))
    kernel.OpenProcess.restype = c.c_void_p
    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        buf = c.create_unicode_buffer(32768)
        size = c.c_ulong(len(buf))
        if kernel.QueryFullProcessImageNameW(c.c_void_p(process), 0, buf, c.byref(size)):
            path = Path(buf.value)
            if path in paths:
                return pid.value, path
    finally:
        kernel.CloseHandle(c.c_void_p(process))
    return None


def _check_google(path):
    ps = _powershell()
    result = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", _VERIFY], cwd=ps.parent,
                            env={**os.environ, "INFINITE_TOKEN_AGY": str(path)}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.returncode == 0


def _probe(helper, pid):
    result = subprocess.run([helper, str(pid), str(os.getpid())], cwd=helper.parent, timeout=33, check=True,
                            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not result.stdout:
        return []
    rows = parse_panel(result.stdout.decode("utf-8"), time.time())
    if not rows:
        raise ValueError("未读到完整的Gemini额度面板")
    return rows


def _binary_identity(path):
    # Authenticode verification itself can advance st_atime on Windows.
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def watch(stop, update):
    """No shell, helper or UI tree reads while the signed app is in the background."""
    paths = app_paths()
    if not paths:
        update("unavailable", [])
        return
    helper = Path(__file__).resolve().parent / "native-host" / "InfiniteToken.Antigravity.exe"
    if not getattr(sys, "frozen", False) or not helper.is_file():
        update("unreadable", [])
        return
    verified = None
    delay = 0
    while not stop.wait(delay):
        delay = 1
        try:
            target = _foreground(paths)
            if not target:
                continue
            pid, path = target
            key = pid, path, _binary_identity(path)
            if verified != key:
                if not _check_google(path):
                    update("unreadable", [])
                    delay = 60
                    continue
                if _binary_identity(path) != key[2] or target != _foreground(paths):
                    continue
                verified = key
            if stop.is_set():
                return
            rows = _probe(helper, pid)
            if stop.is_set():
                return
            if rows:
                update("live", rows)
                delay = 15
            else:
                update("not-open", [])
        except (OSError, ValueError, subprocess.SubprocessError):
            update("unreadable", [])
            delay = 10


def query():
    exe = cli_path()
    if exe is None:
        raise ValueError("未在默认目录找到Antigravity CLI，可手动记录额度。")
    try:
        rows = parse_snapshot(_query(exe), time.time())
    except subprocess.TimeoutExpired as exc:
        raise ValueError("CLI查询超时，请稍后重试。") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("CLI查询失败，请检查网络及CLI订阅账号的登录状态。") from exc
    if not rows:
        raise ValueError("未读到有效的CLI百分比额度和下次重置时间。")
    return rows
