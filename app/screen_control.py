"""화면 사진 찍기와 마우스·키보드 다루기 (윈도우 기본 기능만 사용, 추가 설치 없음).

좌표는 '보낸 화면 사진' 기준 픽셀로 받아서, 실제 화면 좌표로 바꿔 누릅니다.
CLAUDE_VOICE_DRYRUN=1 이면 아무것도 누르지 않고 actions.performed 에 적기만 합니다.
"""
from __future__ import annotations

import base64
import io
import logging
import math
import os
import sys
import time

import actions

log = logging.getLogger("screen")
IS_WIN = sys.platform == "win32"
DRY = lambda: os.environ.get("CLAUDE_VOICE_DRYRUN") == "1"  # noqa: E731

# Claude 가 줄이지 않고 그대로 보는 크기 (긴 변 1568, 28 픽셀 칸 1568 개 이하)
MAX_EDGE, MAX_TOKENS = 1568, 1568


def fit_size(width: int, height: int, max_edge: int = MAX_EDGE, max_tokens: int = MAX_TOKENS) -> tuple[int, int]:
    def fits(w, h):
        return (math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge
                and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens)
    if fits(width, height):
        return width, height
    if height > width:
        h, w = fit_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


class Shot:
    """보낸 사진 한 장 (jpeg base64) 과 실제 화면 크기."""

    def __init__(self, b64: str, width: int, height: int, screen_w: int, screen_h: int):
        self.b64, self.width, self.height = b64, width, height
        self.screen_w, self.screen_h = screen_w, screen_h

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        x = min(max(0, x), self.width - 1)
        y = min(max(0, y), self.height - 1)
        return int(round(x * self.screen_w / self.width)), int(round(y * self.screen_h / self.height))

    def save(self, path) -> None:
        with open(path, "wb") as f:
            f.write(base64.b64decode(self.b64))


def logical_size() -> tuple[int, int]:
    if not IS_WIN or DRY():
        return 1920, 1080
    import ctypes
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def screenshot() -> Shot:
    """주 모니터 사진. 마우스 좌표(논리 픽셀)와 맞추고 Claude 가 줄이지 않는 크기로 맞춤."""
    from PIL import Image
    sw, sh = logical_size()
    if IS_WIN and not DRY():
        from PIL import ImageGrab
        img = ImageGrab.grab()
    else:
        img = Image.new("RGB", (sw, sh), (30, 30, 30))
    img = img.convert("RGB").resize((sw, sh)) if img.size != (sw, sh) else img.convert("RGB")
    w, h = fit_size(sw, sh)
    if (w, h) != (sw, sh):
        img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return Shot(base64.b64encode(buf.getvalue()).decode("ascii"), w, h, sw, sh)


# ---------------------------------------------------------------- 마우스
def _mouse(flag: int, data: int = 0) -> None:
    import ctypes
    ctypes.windll.user32.mouse_event(flag, 0, 0, data, 0)


def click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    actions._record("click", x, y, button, double)
    if not IS_WIN or DRY():
        return
    import ctypes
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}[button]
    for _ in range(2 if double else 1):
        _mouse(down)
        time.sleep(0.03)
        _mouse(up)
        time.sleep(0.08)


def scroll(x: int, y: int, direction: str = "down", amount: int = 5) -> None:
    actions._record("scroll", x, y, direction, amount)
    if not IS_WIN or DRY():
        return
    import ctypes
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    delta = 120 * max(1, min(20, int(amount))) * (-1 if direction == "down" else 1)
    _mouse(0x0800, delta)


# ---------------------------------------------------------------- 창
def foreground() -> dict:
    """앞에 있는 창: {"title", "process", "rect": (l, t, r, b)}"""
    if not IS_WIN or DRY():
        return {"title": getattr(foreground, "fake_title", ""), "process": getattr(foreground, "fake_process", ""),
                "rect": (0, 0, 1920, 1080), "hwnd": 0, "pid": 0}
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = u.GetForegroundWindow()
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    rect = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rect))
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = ""
    h = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        size = wintypes.DWORD(520)
        pbuf = ctypes.create_unicode_buffer(520)
        if k.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
            proc = os.path.basename(pbuf.value)
        k.CloseHandle(h)
    return {"title": buf.value, "process": proc, "rect": (rect.left, rect.top, rect.right, rect.bottom),
            "hwnd": int(hwnd or 0), "pid": int(pid.value)}


def focus_process(process: str) -> dict | None:
    """그 프로그램의 보이는 창을 앞으로 가져옴. 가져왔으면 그 창 정보."""
    actions._record("focus", process)
    if not IS_WIN or DRY():
        return foreground() if process else None
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not u.IsWindowVisible(hwnd) or u.GetWindowTextLengthW(hwnd) == 0:
            return True
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k.OpenProcess(0x1000, False, pid.value)
        if h:
            size = wintypes.DWORD(520)
            pbuf = ctypes.create_unicode_buffer(520)
            if k.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)) and \
                    os.path.basename(pbuf.value).lower() == process.lower():
                found.append(hwnd)
            k.CloseHandle(h)
        return not found

    u.EnumWindows(cb, 0)
    if not found:
        return None
    hwnd = found[0]
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    u.SetForegroundWindow(hwnd)
    time.sleep(0.4)
    return foreground()
