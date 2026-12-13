"""One Windows UI per ledger server, with a browser fallback."""
import os
from pathlib import Path
import subprocess
import threading
import time
import webbrowser

if os.name == "nt":
    import _winapi
else:
    _winapi = None


HOST = Path(__file__).resolve().parent / "native-host" / "InfiniteToken.Window.exe"
BROWSER_GRACE = 180


def open_browser(url):
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if os.environ.get(root):
            edge = Path(os.environ[root]) / "Microsoft/Edge/Application/msedge.exe"
            if edge.is_file():
                try:
                    subprocess.Popen([str(edge), "--app="+url, "--window-size=1400,900", "--no-first-run"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except OSError:
                    continue
    webbrowser.open(url)


class DesktopHost:
    def __init__(self, url, directory, startup_exe="-", background="#111315"):
        self.url = url
        self.profile = str(Path(directory).resolve() / "窗口缓存")
        self.startup_exe = startup_exe
        self.background = background
        self._lock = threading.Lock()
        self._child = None
        self._show_event = None
        self._browser_since = time.monotonic()

    def _release_event(self):
        if self._show_event is not None:
            _winapi.CloseHandle(self._show_event)
            self._show_event = None

    def show(self, tray=False):
        with self._lock:
            if self._child is not None and self._child.poll() is None:
                if not tray:
                    _winapi.SetEvent(self._show_event)
                return
            self._child = None
            self._release_event()
            if _winapi is not None and HOST.is_file():
                pid = str(os.getpid())
                try:
                    # Queue a restore even before WinForms has installed its waiter.
                    self._show_event = _winapi.CreateEventW(0, False, False, "Local\\InfiniteToken.Show." + pid)
                    self._child = subprocess.Popen(
                        [str(HOST), self.url, self.profile, pid, "tray" if tray else "normal",
                         self.startup_exe, self.background],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except OSError:
                    self._release_event()
            # A logon launch must never pop up a browser or leave an invisible process.
            self._browser_since = None if tray else time.monotonic()
            if not tray:
                open_browser(self.url)

    def exit_requested(self, last_visit):
        with self._lock:
            if self._child is not None:
                code = self._child.poll()
                if code is None:
                    # A hidden WebView can throttle or stop sending heartbeats.
                    return False
                self._child = None
                self._release_event()
                # 0 means explicit quit. Browser fallback (2) and crashes get
                # the same grace period even if the window was hidden for hours.
                self._browser_since = None if code == 0 else time.monotonic()
            return (self._browser_since is None or
                    time.monotonic() - max(last_visit, self._browser_since) > BROWSER_GRACE)

    def close(self):
        with self._lock:
            self._release_event()
