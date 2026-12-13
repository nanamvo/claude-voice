"""알림/타이머. 컴퓨터를 껐다 켜도 남도록 파일에 저장합니다."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timedelta

from config import load_json, save_json

log = logging.getLogger("reminders")
FILE = "reminders.json"


class Reminders:
    def __init__(self, on_due):
        self.on_due = on_due
        self._lock = threading.Lock()
        self.items: list[dict] = load_json(FILE, [])
        self._stop = threading.Event()

    def _save(self):
        save_json(FILE, self.items)

    def add(self, due: datetime, label: str, kind: str) -> dict:
        item = {"id": uuid.uuid4().hex[:8], "due": due.isoformat(timespec="seconds"), "label": label, "kind": kind,
                "created": time.time()}
        with self._lock:
            self.items.append(item)
            self.items.sort(key=lambda x: x["due"])
            self._save()
        return item

    def upcoming(self) -> list[dict]:
        with self._lock:
            return list(self.items)

    def cancel(self, all_: bool = False) -> int:
        """전부 또는 가장 최근에 맞춘 것 하나를 지웁니다."""
        with self._lock:
            if not self.items:
                return 0
            if all_:
                n = len(self.items)
                self.items = []
            else:
                self.items.remove(max(self.items, key=lambda x: x.get("created", 0)))
                n = 1
            self._save()
            return n

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="reminders").start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            now = datetime.now()
            due = []
            with self._lock:
                keep = []
                for it in self.items:
                    when = datetime.fromisoformat(it["due"])
                    if when <= now:
                        # 컴퓨터가 꺼져 있던 사이 지나간 알림도 켜지면 알려 드림 (하루 이내만)
                        if now - when < timedelta(days=1):
                            due.append(it)
                    else:
                        keep.append(it)
                if len(keep) != len(self.items):
                    self.items = keep
                    self._save()
            for it in due:
                try:
                    self.on_due(it, late=(now - datetime.fromisoformat(it["due"])) > timedelta(minutes=2))
                except Exception:
                    log.exception("알림 처리 실패")
            time.sleep(1)
