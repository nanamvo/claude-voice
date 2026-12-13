"""게임 중 방해 금지: 지금 게임(또는 전체 화면 앱)을 하고 있는지.

- 윈도우가 알려 주는 상태(SHQueryUserNotificationState): 전체 화면 D3D, 바쁨, 발표 모드
- 보더리스 창 모드: 앞 창이 모니터를 꽉 채우고, 그 프로그램이 게임 폴더(스팀·에픽·커스포지 등)에 있음
- 비서가 켠 게임이 아직 실행 중
"""
from __future__ import annotations

import logging
import os
import sys
import time

log = logging.getLogger("quiet")
IS_WIN = sys.platform == "win32"

QUNS_BUSY, QUNS_D3D, QUNS_PRESENTATION = 2, 3, 4
GAME_DIRS = ("steamapps", "epic games", "riot games", "curseforge", "minecraft", "battle.net",
             "nexon", "netmarble", "smilegate", "ncsoft", "pubg", "ea games", "ubisoft", "xboxgames",
             "windowsapps\\microsoft.minecraft", "gameloop", "hoyoverse", "stove", "games")
NOT_GAMES = ("explorer.exe", "chrome.exe", "msedge.exe", "whale.exe", "firefox.exe", "powerpnt.exe",
             "kakaotalk.exe", "code.exe", "applicationframehost.exe", "searchhost.exe",
             "shellexperiencehost.exe", "lockapp.exe", "steam.exe", "steamwebhelper.exe",
             "epicgameslauncher.exe", "curseforge.exe")


def _notification_state() -> int:
    if not IS_WIN:
        return 0
    try:
        import ctypes
        st = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) == 0:
            return st.value
    except Exception:  # noqa: BLE001
        pass
    return 0


def _foreground_full() -> tuple[bool, str]:
    """(앞 창이 모니터를 꽉 채우는지, 그 프로그램 전체 경로)."""
    if not IS_WIN:
        return False, ""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return False, ""
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    mon = u.MonitorFromWindow(hwnd, 2)
    mi = MI()
    mi.cbSize = ctypes.sizeof(MI)
    u.GetMonitorInfoW(mon, ctypes.byref(mi))
    m = mi.rcMonitor
    full = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    path = ""
    h = k.OpenProcess(0x1000, False, pid.value)
    if h:
        size = wintypes.DWORD(520)
        buf = ctypes.create_unicode_buffer(520)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            path = buf.value
        k.CloseHandle(h)
    return full, path


def looks_like_game(path: str, known_games: list[str] | None = None) -> bool:
    p = (path or "").lower()
    if not p or os.path.basename(p) in NOT_GAMES:
        return False
    if any(g and (p == g.lower() or os.path.dirname(p).startswith(os.path.dirname(g.lower()) + os.sep))
           for g in (known_games or []) if os.path.isabs(g or "")):
        return True
    return any(f"\\{d}\\" in p or f"/{d}/" in p for d in GAME_DIRS)


class GameMode:
    """방해 금지 중인지 알려 주고, 그동안 미룬 알림 수를 셈."""

    def __init__(self, settings: dict, known_games=None):
        self.settings = settings
        self.known_games = known_games or (lambda: [])
        self.launched: set[str] = set()     # 비서가 켠 게임의 실행 파일 이름
        self.held = 0
        self.was_on = False
        self._cache = (0.0, False, "")
        self.reason = ""
        self._off_since = 0.0
        self.settle_sec = 5.0

    def launched_game(self, target: str) -> None:
        t = str(target or "").lower()
        if t.endswith(".exe"):
            self.launched.add(os.path.basename(t))

    def _check(self) -> tuple[bool, str]:
        if not self.settings.get("game_quiet", True):
            return False, ""
        st = _notification_state()
        if st in (QUNS_D3D, QUNS_PRESENTATION):
            return True, "전체 화면"
        try:
            full, path = _foreground_full()
        except Exception:  # noqa: BLE001
            full, path = False, ""
        if path and looks_like_game(path, self.known_games()):
            # 게임 폴더에 있는 프로그램이 앞에 있으면 (보더리스·창 모드 포함)
            return True, os.path.basename(path)
        if full and path and os.path.basename(path).lower() in self.launched:
            return True, os.path.basename(path)
        if st == QUNS_BUSY and full:
            return True, "전체 화면"
        return False, ""

    def on(self) -> bool:
        now = time.time()
        t, val, why = self._cache
        if now - t < 1.0:
            return val
        val, why = self._check()
        self._cache = (now, val, why)
        self.reason = why
        return val

    def hold(self) -> None:
        self.held += 1

    def ended(self) -> int | None:
        """게임이 막 끝났으면 미룬 알림 수, 아니면 None."""
        on = self.on()
        if on:
            self.was_on = True
            self._off_since = 0.0
            return None
        if self.was_on:
            # Alt+Tab 으로 잠깐 나온 건 끝난 게 아님: 5초 동안 게임이 아니어야 끝난 걸로
            now = time.time()
            if not self._off_since:
                self._off_since = now
                return None
            if now - self._off_since < self.settle_sec:
                return None
            self.was_on = False
            self._off_since = 0.0
            n, self.held = self.held, 0
            return n
        return None
