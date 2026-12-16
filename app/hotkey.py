"""어디서든 누르면 비서를 바로 멈추는 단축키 (기본 Ctrl+Alt+Q). 윈도우 RegisterHotKey 만 씀: 키 입력을 엿보지 않음."""
from __future__ import annotations

import logging
import os
import threading

log = logging.getLogger(__name__)
IS_WIN = os.name == "nt"

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
NAMED = {"space": 0x20, "esc": 0x1B, "escape": 0x1B, "pause": 0x13, "end": 0x23, "home": 0x24,
         "insert": 0x2D, "delete": 0x2E}
MOD_NOREPEAT = 0x4000


def parse(spec: str) -> tuple[int, int] | None:
    """'ctrl+alt+q' -> (조합키 값, 가상키 값). 못 읽으면 None. 조합키 없이 글자 하나만은 위험해서 None."""
    parts = [p.strip().lower() for p in (spec or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mods, key = 0, None
    for p in parts:
        if p in MODS:
            mods |= MODS[p]
        elif key is None:
            key = p
        else:
            return None
    if key is None or mods == 0:
        return None
    if len(key) == 1 and (key.isalpha() or key.isdigit()):
        vk = ord(key.upper())
    elif key in NAMED:
        vk = NAMED[key]
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    else:
        return None
    return mods, vk


def start(spec: str, on_press) -> threading.Thread | None:
    """단축키를 걸고 눌리면 on_press() 를 부름. 다른 프로그램이 이미 쓰는 키면 기록만 남기고 그냥 둠."""
    got = parse(spec)
    if not got or not IS_WIN:
        return None
    mods, vk = got

    def run() -> None:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        if not u.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
            log.warning("멈춤 단축키 %s 를 걸지 못했어요 (다른 프로그램이 쓰는 중일 수 있음)", spec)
            return
        log.info("멈춤 단축키 %s 준비", spec)
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:   # WM_HOTKEY
                try:
                    on_press()
                except Exception:  # noqa: BLE001
                    log.exception("멈춤 단축키 처리 실패")

    t = threading.Thread(target=run, daemon=True, name="stop-hotkey")
    t.start()
    return t
