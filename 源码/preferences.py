"""Per-ledger visual preferences, independent of the local HTTP port."""
import json
import os
import threading
from pathlib import Path


class Preferences:
    def __init__(self, directory):
        self.file = Path(directory) / "interface.json"
        self.lock = threading.Lock()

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
        with self.lock:
            current = self._load()
            current.update(changes)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(current, ensure_ascii=False,allow_nan=False),encoding="utf-8")
            os.replace(tmp,self.file)
            return current

