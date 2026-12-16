"""알림/타이머. 컴퓨터를 껐다 켜도 남도록 파일에 저장합니다."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timedelta

from config import load_json, save_json
from korean_time import next_due

log = logging.getLogger("reminders")
FILE = "reminders.json"


def cancel_reply(n: int, p: dict) -> str:
    """지운 결과를 말로. 말한 것('다섯 시', '라면')이 없으면 그렇다고 말하고 아무것도 안 지웠다는 걸 알려 줌."""
    what = (p or {}).get("say", "")
    if n == 0:
        return f"'{what}' 알림은 없어요. 그대로 뒀어요." if what else "지울 알림이 없어요."
    if what:
        return f"{what} 알림 {n}개 지웠어요." if n > 1 else f"{what} 알림 지웠어요."
    return f"알림 {n}개 지웠어요." if n > 1 or (p or {}).get("all") else "방금 맞춘 알림 지웠어요."


class Reminders:
    def __init__(self, on_due):
        self.on_due = on_due
        self._lock = threading.Lock()
        self.items: list[dict] = load_json(FILE, [])
        self._stop = threading.Event()

    def _save(self):
        save_json(FILE, self.items)

    def add(self, due: datetime, label: str, kind: str, repeat: str = "") -> dict:
        item = {"id": uuid.uuid4().hex[:8], "due": due.isoformat(timespec="seconds"), "label": label, "kind": kind,
                "created": time.time()}
        if repeat:
            item["repeat"] = repeat
        with self._lock:
            self.items.append(item)
            self.items.sort(key=lambda x: x["due"])
            self._save()
        return item

    def upcoming(self) -> list[dict]:
        with self._lock:
            return list(self.items)

    def cancel(self, all_: bool = False, at: str = "", label: str = "", span=None) -> int:
        """전부, 말한 시각/이름의 것, 아니면 가장 최근에 맞춘 것 하나를 지웁니다.

        at 은 'HH:MM' — 오전/오후를 안 붙여 말하는 일이 많아서 12시간 기준으로 맞춥니다.
        at/label 을 말했는데 맞는 게 없으면 아무것도 안 지웁니다 (엉뚱한 알림을 지우지 않게)."""
        with self._lock:
            if not self.items:
                return 0
            if all_:
                n = len(self.items)
                self.items = []
            elif at or label or span:
                def hit(it):
                    if span:
                        return span[0] <= it["due"] < span[1]
                    if at:
                        h, m = (int(x) for x in at.split(":"))
                        d = datetime.fromisoformat(it["due"])
                        return d.hour % 12 == h % 12 and d.minute == m
                    return label in it.get("label", "")
                gone = [it for it in self.items if hit(it)]
                if not gone:
                    return 0
                self.items = [it for it in self.items if it not in gone]
                n = len(gone)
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
                            due.append(dict(it))
                        if it.get("repeat"):   # 되풀이 알림은 다음 날(요일)로 넘겨 둠
                            it["due"] = next_due(when, it["repeat"], now).isoformat(timespec="seconds")
                            keep.append(it)
                    else:
                        keep.append(it)
                if due or len(keep) != len(self.items):
                    self.items = sorted(keep, key=lambda x: x["due"])
                    self._save()
            for it in due:
                try:
                    self.on_due(it, late=(now - datetime.fromisoformat(it["due"])) > timedelta(minutes=2))
                except Exception:
                    log.exception("알림 처리 실패")
            time.sleep(1)
