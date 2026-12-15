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


# The Windows app names the *pool*, not the currently selected model. Parse each
# recognized pool header (Gemini and Claude/GPT) and its two remaining percentages.
_HEADER = re.compile(r"(gemini(?:模型|models?)|claude(?:与|和|&|and)gpt(?:模型|models?))")
_LABEL = re.compile(
    r"(每周限额|每周上限|每周限制|周限额|每週限額|每週上限|weeklylimit(?:remaining)?|"
    r"5小时限额|5小时上限|5小时限制|5小時限額|5小時上限|5小時限制|五小时限制|五小时限额|五小時限制|5-?hourlimit(?:remaining)?|fivehourlimit(?:remaining)?)"
)
_REMAINING = re.compile(
    r"([0-9]{1,3}(?:[.,][0-9]{1,2})?)%(?:(?:剩余|剩餘)(?:每周限制|五小时限制|五小時限制|weeklylimit|5-?hourlimit|fivehourlimit)?|remaining|left)|"
    r"(?:剩余|剩餘|remaining)([0-9]{1,3}(?:[.,][0-9]{1,2})?)%"
)
_DURATION = re.compile(
    r"(?:(?P<days>[0-9])(?:天|days?|d))?"
    r"(?:(?P<hours>[0-9]{1,2})(?:小时|小時|hours?|hrs?|h))?"
    r"(?:(?P<minutes>[0-9]{1,2})(?:分钟?|分鐘?|minutes?|mins?|m))?")
_WINDOWS = {
    "Gemini · 7天额度": 7 * 86400,
    "Gemini · 5小时额度": 5 * 3600,
    "Claude与GPT · 7天额度": 7 * 86400,
    "Claude与GPT · 5小时额度": 5 * 3600,
}


def _delay(text, limit):
    # The desktop panel omits a reset when no cycle is active, and rounds
    # relative times. Never fill in a reset based on the nominal window.
    if text.startswith(("resetsin", "refreshesin")):
        text = re.sub(r"^(?:resetsin|refreshesin)", "", text, count=1)
        if text.startswith(("<1m", "<1minute", "afewseconds")):
            return 60
    elif re.search(r"(?:后|後)(?:[重]?(?:置|設)|刷新|更新)", text):
        # Windows OCR can omit 重 and see the small progress ring as O.
        text = re.split(r"(?:后|後)(?:[重]?(?:置|設)|刷新|更新)", text, maxsplit=1)[0]
        if text.endswith(("不到1分钟", "不到1分鐘", "不到1分", "<1分钟", "<1分鐘", "<1分", "几秒", "幾秒")):
            return 60
        suffix = re.search(r"[0-9天小时小時分钟分鐘]+$", text)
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
    """Read only the metering fields. Never return screenshots, raw text or plan details."""
    if (origin not in ("ag-app", "ag-image") or not isinstance(text, str) or len(text) > 16384
            or type(observed_at) not in (int, float) or not 0 < observed_at < 1e11):
        return []
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()
    parts = _HEADER.split(compact)
    if len(parts) < 3:
        return []
    rows = {}
    seen_groups = set()
    for pos in range(1, len(parts), 2):
        hdr, section = parts[pos], parts[pos + 1]
        group = "Gemini" if hdr.startswith("gemini") else "Claude与GPT"
        if group in seen_groups:
            return []
        seen_groups.add(group)
        labels = [
            m for m in _LABEL.finditer(section)
            if not (m.start() > 0 and section[m.start() - 1] == "%")
            and not section[max(0, m.start() - 2):m.start()].endswith(("剩余", "剩餘"))
        ]
        if len(labels) != 2 or labels[0].start() > 160 or labels[1].start() > 512:
            return []
        for index, label in enumerate(labels):
            period = "5小时额度" if label[0].startswith(("5", "five", "五")) else "7天额度"
            window = f"{group} · {period}"
            end = labels[1].start() if index == 0 else label.end() + 96
            field = section[label.end():end]
            match = _REMAINING.match(field)
            if not match or window in rows:
                return []
            value = float((match[1] or match[2]).replace(",", "."))
            if value > 100:
                return []
            delay = _delay(field[match.end():], _WINDOWS[window])
            rows[window] = _panel_row(window, value, observed_at, observed_at + delay if delay else None, origin, group)
    return [rows[window] for window in _WINDOWS if window in rows]


def _panel_row(window, value, observed, reset, origin, group=None):
    shared = group or window.split(" · ", 1)[0]
    return dict(provider="Antigravity", window=window, unit="%", remaining=value, sharedGroup=shared,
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
        for group in ("Gemini", "Claude与GPT"):
            pair = (f"{group} · 7天额度", f"{group} · 5小时额度")
            present = [w for w in pair if w in doc]
            if not present:
                continue
            if len(present) != 2:
                return []
            for window in pair:
                amount, reset = doc[window]
                if type(amount) not in (int, float) or not 0 <= amount <= 100:
                    return []
                if reset is not None and (type(reset) not in (int, float) or not stamp < reset <= stamp + _WINDOWS[window]):
                    return []
                rows.append(_panel_row(window, amount, stamp, reset, origin, group))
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
    if not helper.is_file():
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
                delay = 2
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
