"""Share the foreground's live cursor with the Windows strip while the page sleeps."""
import re
import threading

from strip_data import StripData
from strip_rate import StripRate


class StripChannel:
    def __init__(self, server):
        self.server = server
        self.lock = threading.Lock()
        self.cursor = None
        self.data = StripData(server)

    def read(self, request):
        opts = request.get("options")
        if not isinstance(opts, dict) or not isinstance(opts.get("floating"), bool) or any(
                not isinstance(v, (str, bool, int, type(None))) or isinstance(v, str) and len(v) > 64
                for v in opts.values()) or any(
                not isinstance(opts[k], str) for k in ("tool", "peer", "face") if k in opts):
            raise ValueError("悬浮窗参数无效")
        monitor = request.get("monitor") if opts.get("floating") is True else None
        if opts.get("floating") is True and (
                not isinstance(monitor, str) or not re.fullmatch("[0-9a-f]{32}", monitor)):
            raise ValueError("缺少悬浮窗订阅编号")
        boost = request.get("boost") is True
        # A late response (e.g. after sleep) must not enqueue more readers.
        if not self.lock.acquire(blocking=False):
            raise ValueError("悬浮窗正在刷新")
        try:
            if request.get("handoff") is True:
                for key in ("main", "peer"):
                    value = request.get(key)
                    if isinstance(value, str) and len(value) <= 40:
                        setattr(self.data, key, value)
                self.data.refresh_at = 0
            if self.cursor != monitor:
                self.cursor = monitor
                self.data.pace = StripRate() if monitor else None
            frame = self.server.live.sample(monitor, after=-1) if monitor else {}
            rate = self.data.pace.update(frame, boost) if monitor else {}
            result = self.data.read(opts, frame, boost, force=request.get("refresh") is True)
            result.update(rate)
            return result
        finally:
            self.lock.release()
