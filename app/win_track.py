"""비서가 연 창 기억: '잘못 틀어진 것만 닫아줘'에서 정확히 그 창 하나만 닫으려고.

켜기·열기·틀기를 하기 직전에 떠 있던 창 목록을 찍어 두고, 몇 초 동안 새로 생긴 창을 '비서가 연 창'으로 적음.
창 번호(hwnd)와 프로그램 이름, 연 일, 연 시각만 이 PC 메모리에 둠 (파일로 남기지 않음).
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger("claude-voice")

KEEP_SEC = 3 * 3600
MAX_ITEMS = 30


@dataclass
class Opened:
    hwnd: int
    title: str
    exe: str
    what: str            # 무엇을 하다가 열렸는지 ('유튜브 윤가놈', '메모장 켜기')
    url: str = ""
    at: float = field(default_factory=time.time)


_items: list[Opened] = []
_lock = threading.Lock()
_watch: dict = {"before": None, "what": "", "url": "", "until": 0.0}


def _wins():
    import winctl
    try:
        return winctl.windows()
    except Exception:  # noqa: BLE001
        return []


def start(what: str, url: str = "", wait: float = 8.0) -> None:
    """지금 떠 있는 창을 찍어 둠. 이후 poll() 이 새 창을 찾음. 윈도에서는 따로 몇 초 동안 찾아 봄."""
    _watch.update(before={w.hwnd for w in _wins()}, what=what, url=url, until=time.time() + wait)
    if sys.platform == "win32":
        def run() -> None:
            end = _watch["until"]
            while time.time() < end and _watch["until"] == end:
                time.sleep(0.5)
                poll()
        threading.Thread(target=run, daemon=True, name="win-track").start()


def set_url(url: str) -> None:
    """연 주소를 나중에 알게 됐을 때 (다시 열기용)."""
    _watch["url"] = url
    with _lock:
        for it in _items:
            if time.time() - it.at < 15 and not it.url:
                it.url = url


def poll() -> list[Opened]:
    """찍어 둔 뒤로 새로 생긴 창을 '비서가 연 창'으로 적음. 새로 적은 것을 돌려줌."""
    before = _watch.get("before")
    if before is None or time.time() > _watch["until"] + 1:
        return []
    new: list[Opened] = []
    for w in _wins():
        if w.hwnd in before:
            continue
        before.add(w.hwnd)
        it = Opened(w.hwnd, w.title, w.exe, _watch["what"], _watch["url"])
        new.append(it)
    if new:
        with _lock:
            _items.extend(new)
            del _items[:-MAX_ITEMS]
        for it in new:
            log.info("비서가 연 창: %s (%s)", it.exe, it.what)
    return new


def record(w, what: str, url: str = "") -> None:
    """창을 직접 적음 (시험·이미 아는 경우)."""
    with _lock:
        _items.append(Opened(w.hwnd, w.title, w.exe, what, url))
        del _items[:-MAX_ITEMS]


def opened(alive_only: bool = True) -> list[Opened]:
    """비서가 연 창, 최근 것부터. 이미 닫힌 창·오래된 것은 뺌. 제목은 지금 제목으로 바꿔 줌."""
    poll()
    now = time.time()
    with _lock:
        items = [it for it in _items if now - it.at < KEEP_SEC]
    if alive_only:
        live = {w.hwnd: w for w in _wins()}
        out = []
        for it in items:
            if it.hwnd in live:
                it.title = live[it.hwnd].title
                out.append(it)
        items = out
    return sorted(items, key=lambda it: -it.at)


def is_ours(hwnd: int) -> Opened | None:
    for it in opened():
        if it.hwnd == hwnd:
            return it
    return None


def forget(hwnd: int) -> None:
    with _lock:
        _items[:] = [it for it in _items if it.hwnd != hwnd]


def clear() -> None:
    with _lock:
        _items.clear()
    _watch.update(before=None, until=0.0)
