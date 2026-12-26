"""Infinite Token — local Windows desktop launcher and loopback API."""
import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ledger import Ledger, ZONE
from insights import Insights
from live_usage import LiveMonitors
import migration
import extra_sources
import desktop_activity
import antigravity_quota
from flow import ProjectFlow
from preferences import Preferences
from updates import UpdateManager
from install_update import cleanup_finished, cleanup_previous, start_install
from desktop_host import DesktopHost
from strip_channel import StripChannel

VERSION = "1.5.5"
BASE = Path(sys.executable).resolve().parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
HEARTBEAT = b"""(() => {
function ping() {fetch('/api/heartbeat',{method:'POST',headers:{'X-Infinite-Token':'1'},cache:'no-store'}).catch(()=>{});}
ping();setInterval(ping,25000);document.addEventListener('visibilitychange',ping);
})();"""


def launch_background(preferences):
    """Only a hex color may be embedded in the initial HTML and native command."""
    color = preferences.get("themeBg")
    return color if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#111315"


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send_content(self,data,mime,status=200):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            pass

    def result(self,obj,status=200):
        self.send_content(json.dumps(obj,ensure_ascii=False,allow_nan=False).encode(),"application/json; charset=utf-8",status)

    def same_host(self):
        return self.headers.get("Host") == self.server.address

    def do_GET(self):
        if not self.same_host():
            return self.result({"error":"地址无效"},403)
        self.server.last_visit = time.monotonic()
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/health":
                return self.result({"name":"Infinite Token","version":VERSION,"instance":self.server.instance,"pid":os.getpid()})
            if path == "/api/update":
                return self.result(update_view(self.server))
            if path == "/api/installed-notes":
                return self.result({"version": VERSION, "notes": self.server.updates.installed_notes()})
            if path == "/api/status":
                return self.result(self.server.ledger.status())
            if path == "/api/prices/status":
                return self.result(self.server.prices.describe(self.server.ledger.price_status()))
            if path == "/api/preferences":
                return self.result(self.server.preferences.get())
            if path == "/api/live":
                after = int(query["after"][0]) if "after" in query else None
                frame = self.server.live.sample(query.get("monitor", [None])[0], after=after)
                return self.result(dict(frame, changeId=self.server.ledger.change_id))
            if path == "/api/quotas":
                return self.result(self.server.insights.quotas(force=query.get("refresh") == ["1"]))
            if path == "/api/desktop-activity":
                return self.result(desktop_activity.activity(self.server.ledger, query.get("source",[""])[0],
                                                            peer=query.get("peer",[None])[0],
                                                            include_totals=query.get("totals")==["1"]))
            if path == "/api/habits":
                day = dt.date.fromisoformat(query.get("date", [dt.datetime.now(ZONE).date().isoformat()])[0])
                return self.result(self.server.insights.habits(day.isoformat(), int(query.get("days", ["7"])[0]),
                                   query.get("source", [""])[0], query.get("model", [""])[0]))
            if path == "/api/estimate":
                return self.result(estimate(self.server.ledger, query))
            if path == "/api/source-roots":
                return self.result({"roots":extra_sources.read_roots(self.server.ledger.directory)})
            if path == "/api/projects":
                return self.result({"projects":self.server.ledger.recent_projects()})
            if path in ("/api/data","/api/receipt","/api/flow"):
                today = dt.datetime.now(ZONE).date().isoformat()
                day = dt.date.fromisoformat(query.get("date",[today])[0]).isoformat()
                if path in ("/api/data","/api/flow"):
                    days = min(366,max(1,int(query.get("days",["7"])[0])))
                    if path == "/api/flow":
                        return self.result(self.server.flow.read(day,days))
                    data = self.server.ledger.data(day, days, trend_end=query.get("trendEnd",[None])[0])
                    data["priceStatus"] = self.server.prices.describe(data["priceStatus"])
                    return self.result(data)
                return self.result(self.server.ledger.receipt(day,query.get("model",[None])[0],
                    query.get("source",[None])[0],query.get("period",["day"])[0],query.get("company",[None])[0]))
            if path == "/lifecycle.js":
                return self.send_content(HEARTBEAT,"text/javascript")
            file = (WEB / urllib.parse.unquote(path).lstrip("/")).resolve()
            if path == "/":
                file = WEB / "index.html"
            if not file.is_relative_to(WEB.resolve()) or not file.is_file():
                return self.result({"error":"资源不存在"},404)
            data = file.read_bytes()
            if file.name == "index.html":
                self.server.last_visit = time.monotonic()
                background = launch_background(self.server.preferences.get()).encode("ascii")
                data = data.replace(b"<html ", b'<html style="--bg:' + background + b'" ', 1)
                if self.server.tray_launch:
                    data = data.replace(b'<script src="/startup.js"></script>', b'')
                data = data.replace(b"</body>",b'<script src="/lifecycle.js"></script></body>')
            mime = {".js":"text/javascript",".css":"text/css",".html":"text/html",
                    ".svg":"image/svg+xml",".woff2":"font/woff2"}.get(file.suffix,mimetypes.guess_type(file.name)[0] or "application/octet-stream")
            self.send_content(data,mime)
        except (ValueError,OverflowError):
            self.result({"error":"日期、时间范围或数值无效"},400)
        except Exception as exc:
            self.result({"error":"读取失败","type":type(exc).__name__},500)

    def do_POST(self):
        if not self.same_host() or self.headers.get("X-Infinite-Token") != "1" or self.headers.get("Origin") not in (None,self.server.url):
            return self.result({"error":"仅接受本地应用操作"},403)
        path = urllib.parse.urlsplit(self.path).path
        if self.server.preparing_install.is_set() and path != "/api/heartbeat":
            return self.result({"error":"正在准备重启，请稍候"},409)
        if path in ("/api/update/check","/api/update/download","/api/update/later","/api/update/skip"):
            manager = self.server.updates
            try:
                if path.endswith("/check"):
                    manager.check(manual=True)
                elif path.endswith("/download"):
                    manager.download()
                else:
                    manager.dismiss(path.rsplit("/",1)[1])
                return self.result(update_view(self.server))
            except (ValueError,RuntimeError,OSError) as exc:
                return self.result({"error":str(exc)[:240]},409)
        if path in ("/api/preferences","/api/source-roots","/api/quotas","/api/live/stop","/api/projects/assign","/api/strip",
                    "/api/quotas/image/preview","/api/quotas/image"):
            try:
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= 16384:
                    return self.result({"error":"配置数据大小无效"},400)
                data = json.loads(self.rfile.read(size))
                if not isinstance(data,dict):
                    raise ValueError("无效的配置")
                if path == "/api/strip":
                    return self.result(self.server.strip.read(data))
                if path == "/api/preferences":
                    return self.result(self.server.preferences.save(data))
                if path in ("/api/quotas/image/preview","/api/quotas/image"):
                    text, stamp = data.get("text"), data.get("observedAt")
                    if path.endswith("/preview"):
                        now = time.time()
                        rows = antigravity_quota.parse_panel(text, stamp, "ag-image")
                        if not rows:
                            raise ValueError("请截取包含模型组、每周和5小时剩余百分比的完整用量面板。")
                        if stamp > now or not antigravity_quota.active_panel(rows, now):
                            raise ValueError("截图已过期或时间不正确，请重新截图。")
                        return self.result({"rows":antigravity_quota.active_panel(rows, now)})
                    return self.result(self.server.insights.save_antigravity_image(text,stamp))
                if path == "/api/quotas":
                    return self.result(self.server.insights.save_quota(data))
                if path == "/api/projects/assign":
                    return self.result(self.server.ledger.assign_project(data["source"], data["session"], data["project"]))
                if path == "/api/live/stop":
                    self.server.live.stop(data["monitor"])
                    return self.result({"ok":True})
                extra_sources.set_roots(self.server.ledger.directory, data["source"], data["paths"])
                self.server.ledger.request_scan(after_current=True)
                return self.result({"roots":extra_sources.read_roots(self.server.ledger.directory)})
            except (ValueError,KeyError,TypeError,OSError) as exc:
                return self.result({"error":str(exc)[:240]},400)
        if path == "/api/window" and self.headers.get("X-App-Instance")==self.server.instance:
            self.server.prices.check()
            self.server.desktop.show()
            return self.result({"ok":True})
        if path == "/api/heartbeat":
            self.server.last_visit = time.monotonic()
            return self.result({"ok":True})
        if path == "/api/scan":
            return self.result(self.server.ledger.request_scan(incremental=self.headers.get("X-Infinite-Incremental")=="1"),202)
        if path == "/api/models/refresh":
            # Scan and fetch independently. The catalog swap and file imports
            # serialize on the ledger's worker lock to preserve billing order.
            self.server.ledger.request_scan(after_current=True)
            return self.result(self.server.prices.check(manual=True), 202)
        if path == "/api/prices/refresh":
            return self.result(self.server.prices.check(manual=True),202)
        self.result({"error":"操作不存在"},404)


def estimate(ledger, query):
    day = dt.date.fromisoformat(query.get("date", [""])[0])
    clock = dt.time.fromisoformat(query.get("time", ["12:00"])[0])
    model = query.get("model", [""])[0]
    if clock.tzinfo is not None or not model or len(model) > 180:
        raise ValueError("无效的请求参数")
    amounts = {key: int(query.get(key, [0])[0]) for key in
               ("input", "cached", "output", "write5", "write30", "write1h", "write12h")}
    if any(n < 0 or n > 10**12 for n in amounts.values()):
        raise ValueError("Token数超出范围")
    event = dict(amounts, model=model, ts=dt.datetime.combine(day, clock, ZONE).isoformat(),
                 total=sum(amounts.values()), complete=True, single_request=True)
    return ledger.quote_event(event, day.isoformat())


def update_view(server):
    state = server.updates.status()
    try:
        result = json.loads((server.ledger.directory/"update-result.json").read_text(encoding="utf-8-sig"))
        if not isinstance(result,dict) or result.get("status") not in ("ok","failed"):
            result = None
    except (OSError,ValueError):
        result = None
    return {**state,"installResult":result}


def install_release(server,archive,version,digest,restart_args):
    server.preparing_install.set()
    try:
        deadline = time.monotonic() + 150
        while server.ledger.status()["scanning"] or server.ledger.live_busy or server.ledger.price_busy:
            if time.monotonic() >= deadline:
                raise RuntimeError("账本仍在更新，请稍后重试安装")
            time.sleep(.25)
        start_install(archive,digest,version,server.ledger.directory,restart_args)
    except Exception:
        server.preparing_install.clear()
        raise
    # Allow the current UI to show the final state before the old instance exits.
    threading.Timer(1.2,server.shutdown).start()


_RETRY_BACKOFF = (120, 300, 900, 1800, 3600)


def next_price_check(status, failures, now):
    """A retry never defers the following Beijing day's first check."""
    try:
        previous = dt.datetime.fromisoformat(str(status.get("attempted")).replace("Z","+00:00"))
        if previous.tzinfo is None:
            previous = previous.replace(tzinfo=ZONE)
        previous = previous.astimezone(ZONE)
    except (ValueError, OverflowError):
        return now
    if previous.date() != now.date():
        return now
    midnight = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), ZONE)
    if status.get("state") in ("failed","partial"):
        seconds = _RETRY_BACKOFF[min(max(0, failures), len(_RETRY_BACKOFF) - 1)]
        return min(midnight, previous + dt.timedelta(seconds=seconds))
    return midnight


def needs_refresh(ledger, failures=0):
    now = dt.datetime.now(ZONE)
    status = ledger.price_status()
    return not status.get("refreshing") and next_price_check(status, failures, now) <= now


class PriceSchedule:
    """Share one in-flight request and retry clock across launch, restore and maintenance."""
    def __init__(self, ledger, enabled):
        self.ledger = ledger
        self.enabled = enabled
        self.lock = threading.Lock()
        self.retry_day = None
        self.failures = 0
        self.last_discovery = float("-inf")

    def describe(self, status):
        result = dict(status, autoRefresh=self.enabled)
        if self.enabled and not status.get("refreshing"):
            due = next_price_check(status, self.failures, dt.datetime.now(ZONE))
            result["nextCheck"] = due.isoformat(timespec="seconds")
        return result

    def check(self, *, manual=False):
        # Only the decision and worker start are serialized, never the network I/O.
        with self.lock:
            status = self.ledger.price_status()
            if status.get("refreshing") or not (manual or self.enabled):
                return status
            now = dt.datetime.now(ZONE)
            new_day = self.retry_day != now.date()
            retry = status.get("state") in ("failed","partial")
            if new_day or not retry or manual:
                self.retry_day = now.date()
                self.failures = 0
            moment = time.monotonic()
            discover = self.ledger.new_model_check.is_set() and moment - self.last_discovery >= 30
            if not manual and not discover and next_price_check(status, self.failures, now) > now:
                return status
            if retry and not (new_day or manual or discover):
                self.failures += 1
            self.last_discovery = moment
            return self.ledger.refresh_prices()


def maintain(server,standalone,auto_prices):
    last_scan = time.monotonic()
    # The worker verifies this new process, writes its result and releases
    # its executable after startup. Wait for the first successful ledger scan.
    cleanup_at = last_scan + 6 if getattr(sys, "frozen", False) else None
    cleanup_deadline = last_scan + 100
    last_live = float("-inf")
    while not server.stopping.wait(1 if standalone else 5):
        moment = time.monotonic()
        if server.preparing_install.is_set():
            continue
        if cleanup_at is not None and moment >= cleanup_at:
            cleanup_finished(BASE)
            status = server.ledger.status()
            result = update_view(server).get("installResult") or {}
            if (result.get("status") == "ok" and result.get("version") == VERSION
                    and not status["scanning"] and not status.get("error")):
                cleanup_previous(server.ledger.directory, VERSION)
                cleanup_at = None
            else:
                cleanup_at = moment + 5 if moment < cleanup_deadline else None
        if standalone and server.desktop.exit_requested(server.last_visit):
            # Finish running jobs without scheduling new scans on the way out.
            if (server.ledger.status()["scanning"] or server.ledger.live_busy or server.ledger.price_busy
                    or server.updates.status()["phase"] in ("downloading","installing")):
                continue
            server.shutdown()
            return
        if moment-last_scan >= server.preferences.scan_seconds():
            server.ledger.request_scan(incremental=True)
            last_scan = moment
        if moment - last_live >= 3 and server.ledger.flush_live():
            last_live = moment
        if auto_prices:
            # Re-evaluate the wall clock on every existing tick. This also
            # catches sleep/resume or a previous day's worker finishing late.
            server.prices.check()


def previous_instance(path):
    try:
        state = json.loads(path.read_text(encoding="utf8"))
        port = int(state["port"])
        url = f"http://127.0.0.1:{port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url+"/api/health",timeout=1) as reply:
            obj = json.load(reply)
        if obj.get("instance")==state.get("instance") and obj.get("name")=="Infinite Token":
            return url
    except (OSError,ValueError,KeyError):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description="Infinite Token V"+VERSION)
    parser.add_argument("--data-dir",type=Path)
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--tray",action="store_true",help="静默启动到Windows系统托盘")
    parser.add_argument("--no-price-refresh",action="store_true")
    parser.add_argument("--no-update-check",action="store_true",help="启动时跳过联网检查软件版本")
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--port-file",type=Path)
    parser.add_argument("--version",action="version",version=VERSION)
    args = parser.parse_args()
    use_default = args.data_dir is None
    if use_default:
        args.data_dir = BASE/"数据"
    args.data_dir.mkdir(parents=True,exist_ok=True)
    descriptor = args.data_dir / "instance.json"
    # Windows automatically releases the byte-range lock if a process exits abruptly.
    lock = (args.data_dir / "instance.lock").open("a+b")
    if os.name == "nt":
        import msvcrt
        if not lock.seek(0,2):
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            for _ in range(30):
                existing = previous_instance(descriptor)
                if existing:
                    if not args.no_browser and not args.tray:
                        try:
                            state = json.loads(descriptor.read_text(encoding="utf8"))
                            request = urllib.request.Request(existing+"/api/window",method="POST",data=b"",
                                headers={"X-Infinite-Token":"1","X-App-Instance":state["instance"]})
                            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=3):
                                pass
                        except (OSError,ValueError,KeyError):
                            webbrowser.open(existing)
                    if args.port_file:
                        args.port_file.write_text(existing,encoding="utf8")
                    return
                time.sleep(.15)
            raise RuntimeError("同一数据目录的程序正在启动，请稍后再打开。")
    with lock, ThreadingHTTPServer(("127.0.0.1",args.port),Handler) as server:
        server.daemon_threads = True
        server.address = f"127.0.0.1:{server.server_address[1]}"
        server.url = "http://"+server.address
        server.instance = secrets.token_hex(16)
        server.stopping = threading.Event()
        server.preparing_install = threading.Event()
        server.last_visit = time.monotonic()
        if use_default:
            migration.install_previous(BASE,args.data_dir)
        server.ledger = Ledger(args.data_dir)
        server.prices = PriceSchedule(server.ledger, not args.no_price_refresh)
        server.flow = ProjectFlow(server.ledger)
        server.preferences = Preferences(args.data_dir)
        server.insights = Insights(server.ledger, server.preferences)
        server.live = LiveMonitors(server.ledger.directory, on_usage=server.ledger.live_usage)
        server.strip = StripChannel(server)
        portable = getattr(sys,"frozen",False) and os.name == "nt"
        server.tray_launch = args.tray
        server.desktop = DesktopHost(server.url, args.data_dir, sys.executable if portable and use_default else "-",
                                     launch_background(server.preferences.get()))
        if portable:
            cleanup_finished(BASE)
        restart_args = []
        if not use_default:
            restart_args.extend(["--data-dir",str(args.data_dir.resolve())])
        for flag, enabled in (("--no-browser",args.no_browser),("--no-price-refresh",args.no_price_refresh),("--no-update-check",args.no_update_check)):
            if enabled:
                restart_args.append(flag)
        if args.port:
            restart_args.extend(["--port",str(args.port)])
        # The worker's temporary port file is removed after verification.
        # Never forward it as a caller-supplied path on a second in-app upgrade.
        if args.port_file and not (args.port_file.name == "port" and
                                   args.port_file.parent.name.startswith(".infinite-token-update-")):
            restart_args.extend(["--port-file",str(args.port_file.resolve())])
        def on_ready(archive,version,digest):
            install_release(server,archive,version,digest,restart_args)
        server.updates = UpdateManager(args.data_dir,VERSION,on_ready if portable else None)
        descriptor.write_text(json.dumps(dict(port=server.server_port,instance=server.instance)),encoding="utf8")
        if args.port_file:
            args.port_file.write_text(server.url,encoding="utf8")
        server.ledger.request_scan(incremental=True)
        if not args.no_update_check:
            server.updates.check()
        server.prices.check()
        try:
            if not args.no_browser:
                server.desktop.show(tray=args.tray)
                server.insights.start_desktop_readers(server.stopping)
            threading.Thread(target=maintain,args=(server,not args.no_browser,not args.no_price_refresh),daemon=True).start()
            server.serve_forever(poll_interval=.3)
        except KeyboardInterrupt:
            pass
        finally:
            server.stopping.set()
            server.desktop.close()
            server.live.shutdown()
            descriptor.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if os.name == "nt" and getattr(sys,"frozen",False):
            if "--tray" in sys.argv:
                raise SystemExit(1) from None
            import ctypes
            ctypes.windll.user32.MessageBoxW(0,str(error),"Infinite Token启动失败",0x10)
        else:
            raise

