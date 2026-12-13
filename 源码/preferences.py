"""Per-ledger visual preferences, independent of the local HTTP port."""
import json
import os
import threading
from pathlib import Path


class Preferences:
    def __init__(self, directory):
        self.file = Path(directory) / "interface.json"
        self.lock = threading.Lock()
        self._scan_minutes = self._load().get("scanMinutes", 3)

    def scan_seconds(self):
        return 60 if self._scan_minutes == 1 else 180

    def _load(self):
        try:
            values = json.loads(self.file.read_text(encoding="utf-8"))
            return values if isinstance(values,dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self):
        with self.lock:
            return self._load()

    def save(self, changes):
        if not isinstance(changes, dict) or len(changes)>16:
            raise ValueError("界面设置格式无效")
        for key, value in changes.items():
            if not isinstance(key,str) or len(key)>48 or not key.isidentifier():
                raise ValueError("界面设置名称无效")
            if type(value) not in (str, bool, int, float) or len(str(value))>150:
                raise ValueError("界面设置值无效")
            if key == "scanMinutes" and (type(value) is not int or value not in (1, 3)):
                raise ValueError("扫描间隔可设为1或3分钟")
            if key == "habitDays" and (type(value) is not int or value not in (7, 30)):
                raise ValueError("报告周期可选7天或30天")
            if key == "weeklyTokenGoal" and (type(value) is not int or not 0 <= value <= 10**15):
                raise ValueError("每周目标须为0至一千万亿的整数")
            if key in ("habitSource", "habitModel") and not isinstance(value, str):
                raise ValueError("报告筛选项无效")
            if key == "sidebarWidth" and (type(value) is not int or not 68 <= value <= 320):
                raise ValueError("侧栏宽度须在68至320像素之间")
            if key in ("habitsEnabled","reduceMotion","codexWeeklyOnly") and type(value) is not bool:
                raise ValueError("开关选项无效")
            if key in ("themeBg","themePanel","themeAccent") and (
                not isinstance(value,str) or len(value)!=7 or value[0]!="#" or
                any(ch not in "0123456789abcdefABCDEF" for ch in value[1:])
            ):
                raise ValueError("请选择六位十六进制颜色")
        with self.lock:
            current = self._load()
            current.update(changes)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(current, ensure_ascii=False,allow_nan=False),encoding="utf-8")
            os.replace(tmp,self.file)
            self._scan_minutes = current.get("scanMinutes", 3)
            return current

