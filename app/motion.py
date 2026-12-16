"""움직임 줄이기: 윈도우 '애니메이션 효과'를 끈 사람에게는 노치도 차분하게.

설정 reduce_motion: "auto"(기본, 윈도우 설정을 따름) / true / false.
윈도우 값은 SystemParametersInfo(SPI_GETCLIENTAREAANIMATION) 로 읽고 30초마다만 다시 봄."""
from __future__ import annotations

import sys
import time

_cache = {"at": 0.0, "val": False}


def windows_animations_off() -> bool:
    if sys.platform != "win32":
        return False
    now = time.time()
    if now - _cache["at"] < 30:
        return _cache["val"]
    val = False
    try:
        import ctypes
        on = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):
            val = not bool(on.value)
    except Exception:  # noqa: BLE001
        val = False
    _cache.update(at=now, val=val)
    return val


def reduced(settings: dict | None) -> bool:
    v = (settings or {}).get("reduce_motion", "auto")
    if isinstance(v, bool):
        return v
    if str(v).lower() in ("true", "on", "1", "켬"):
        return True
    if str(v).lower() in ("false", "off", "0", "끔"):
        return False
    return windows_animations_off()
